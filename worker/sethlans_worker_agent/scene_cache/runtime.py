# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The process's scene cache: start, retry, and the poll gate (Blender scenes
SC-WK-1, SC-WK-2, SC-WK-6).

``startup()`` runs once before the first poll (``agent.main``). It opens
the cache (``root.open_scene_cache``). If preparing, locking or recovery
fails:

* the worker logs one ERROR with the reason;
* a daemon thread retries every ``RETRY_SECONDS`` (10 min), off the poll
  thread, and publishes its result (the cache, or the reason);
* until it succeeds, ``blender_jobs_allowed()`` is False, so the poll
  leaves out ``available_versions`` and the manager hands out no Blender
  job (BS-MGR-15). Unreal polling is unaffected.

The gate is **closed by default** (concurrency review C23-5):
``blender_jobs_allowed()`` is ``_started and not _failed``, and only a
successful open (``startup()`` or a retry publishing the cache; a test's
``install_for_tests`` / ``open_for_tests``) sets ``_started``, so the gate
stays closed while the open runs (R2-4). Before it, ``current()`` raises "Scene cache unavailable: the
scene cache has not started".

``reason()`` keeps the full reason for the worker's log; a job that still
meets an unusable cache gets the fixed ``NOT_READY`` text, never a local
path (SC-WK-5).

The published state (``_cache``, ``_reason``, ``_failed``, ``_started``) is
guarded by ``_lock``, a leaf lock: nothing else is taken while it is held,
and the cache is opened outside it.
"""
import logging
import threading
from pathlib import Path
from typing import Optional

from sethlans_worker_agent.project_archive import eviction
from sethlans_worker_agent.scene_cache import root
from sethlans_worker_agent.scene_cache.errors import SceneCacheUnavailable

logger = logging.getLogger(__name__)

RETRY_SECONDS = 600
NOT_STARTED = "the scene cache has not started"
NOT_READY = "the scene cache could not be opened (see the worker log)"

_lock = threading.Lock()  # leaf: guards the published state below
_cache: Optional[root.SceneCache] = None
_reason = ''
_failed = False
_started = False
_settings: Optional[root.StartSettings] = None
_thread: Optional[threading.Thread] = None
_stop: Optional[threading.Event] = None


def default_settings() -> root.StartSettings:
    """The configured root, limits and legacy folders (``config``, ``config_scenes``, ``config_unreal``)."""
    from sethlans_worker_agent import config, config_scenes, config_unreal
    from sethlans_worker_agent.project_archive.cache import CacheLimits
    limits = CacheLimits(cache_max_bytes=config_scenes.CACHE_MAX_GB * config_scenes.GIB,
                         min_free_bytes=config_scenes.MIN_FREE_GB * config_scenes.GIB,
                         max_age_seconds=config_scenes.MAX_AGE_DAYS * config_scenes.DAY_SECONDS)
    return root.StartSettings(root=Path(config.SCENE_CACHE_DIR), unreal_dir=config_unreal.CACHE_DIR,
                              assets_dir=Path(config.LEGACY_ASSETS_DIR), temp_dir=Path(config.WORKER_TEMP_DIR),
                              limits=limits, stall_seconds=float(config_scenes.STALL_SECONDS))


def _publish(cache: Optional[root.SceneCache], reason: str) -> None:
    """Publish the open result; only a usable cache marks the cache started (R2-4: no open gate mid-open)."""
    global _cache, _reason, _failed, _started
    with _lock:
        _cache, _reason, _failed = cache, reason, cache is None
        if cache is not None:
            _started = True


def _try_open(settings: root.StartSettings) -> Optional[root.SceneCache]:
    try:
        cache = root.open_scene_cache(settings)
    except SceneCacheUnavailable as exc:
        _publish(None, exc.reason)
        return None
    except Exception as exc:  # noqa: BLE001 - fail closed, never crash the worker
        logger.exception("Opening the scene cache failed.")
        _publish(None, f"the scene cache could not be opened ({type(exc).__name__})")
        return None
    _publish(cache, '')
    return cache


def startup(settings: Optional[root.StartSettings] = None, *, stop_event=None,
            retry_seconds: float = RETRY_SECONDS) -> bool:
    """Open the scene cache once; on failure log one ERROR and start the retry thread. Never raises."""
    global _settings, _thread, _stop
    settings = settings or default_settings()
    with _lock:
        _settings = settings
    if _try_open(settings) is not None:
        logger.info("Scene cache ready at %s.", settings.root)
        return True
    logger.error("Scene cache unavailable: %s. No Blender job is taken until it is fixed; retrying every %d min.",
                 reason(), int(retry_seconds // 60))
    stop = stop_event if stop_event is not None else threading.Event()
    thread = threading.Thread(target=_retry_loop, args=(stop, retry_seconds), name='scene-cache-retry', daemon=True)
    with _lock:
        _thread, _stop = thread, stop
    thread.start()
    return False


def retry_now() -> bool:
    """One retry (the retry thread's step); True when the cache is usable."""
    with _lock:
        settings, ready = _settings, _cache is not None
    if ready:
        return True
    if settings is None:
        return False
    if _try_open(settings) is None:
        return False
    logger.info("Scene cache ready at %s after a retry; Blender jobs are taken again.", settings.root)
    return True


def _retry_loop(stop: threading.Event, retry_seconds: float) -> None:
    try:
        while not stop.wait(retry_seconds):
            if retry_now():
                return
    except Exception:  # noqa: BLE001 - a crashed retry thread must not take the worker down
        logger.exception("The scene cache retry thread failed.")


def blender_jobs_allowed() -> bool:
    """True only once startup ran and the cache is usable (closed by default, C23-5)."""
    with _lock:
        return _started and not _failed


def reason() -> str:
    with _lock:
        return _reason


def current() -> root.SceneCache:
    """The usable scene cache; raises ``SceneCacheUnavailable`` with the reason."""
    with _lock:
        cache, why = _cache, (NOT_READY if _reason else NOT_STARTED)
    if cache is None:
        raise SceneCacheUnavailable(why)
    return cache


def evict_old() -> int:
    """Age eviction after a job's report (SC-WK-6); never raises."""
    with _lock:
        cache = _cache
    if cache is None:
        return 0
    try:
        return eviction.evict_older_than(cache.archive, cache.archive.limits.max_age_seconds)
    except Exception:  # noqa: BLE001 - housekeeping must not fail the job thread
        logger.exception("Scene cache age eviction failed.")
        return 0


def install_for_tests(cache: Optional[root.SceneCache], why: str = '') -> None:
    """Tests: publish ``cache`` (or an unusable cache with ``why``) as if startup had run."""
    global _started
    _publish(cache, why)
    with _lock:
        _started = True


def open_for_tests() -> None:
    """Tests: open the poll gate with no cache, as after a successful start (executor tests fake the scope)."""
    global _started, _failed
    with _lock:
        _started, _failed = True, False


def reset_for_tests() -> None:
    """Forget the state, stop the retry thread and drop the root's owner lock."""
    global _cache, _reason, _failed, _settings, _thread, _stop, _started
    with _lock:
        thread, stop, settings, cache = _thread, _stop, _settings, _cache
        _cache, _reason, _failed, _settings, _thread, _stop = None, '', False, None, None, None
        _started = False
    if cache is not None:
        cache.archive.close()
    if stop is not None:
        stop.set()
    if thread is not None:
        thread.join(5)
    if settings is not None:
        root.release(settings.root)
