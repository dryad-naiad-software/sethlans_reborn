# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unreal startup checks and process-wide Unreal state (Unreal foundation
FR-WD-6, FR-WD-7, FR-WC-3/4/6/7, FR-WD-10).

``startup()`` runs once per process and only when
``config_unreal.ENABLED`` is true (callers check that first, NF-6). In
order, stopping at the first failure:

0. the system cannot render Unreal, or the worker runs as root
   (``system_gate``); no engine is looked for then. Next, a setting that
   cannot be used on this system (``system_gate.refused_setting``);
1. Windows remote symlink evaluation enabled (Sec N5; read once);
2. ``SETHLANS_UNREAL_SHARE`` invalid (FR-WC-7);
3. ``CACHE_DIR`` invalid, not ours, its ACL not verifiable (FR-WC-3/4);
4. the owner lock held by another process (FR-WC-6); only after the
   lock is held are the marker and the write test written (Sec S2).

These "static" reasons hold until restart; so does any reason set later
with ``disable_until_restart`` (e.g. surviving Unreal processes,
FR-UE-11). When none applies, the share-check thread and the GPU memory
sampler start; startup waits at most ``FIRST_SAMPLE_DEADLINE_S`` for the
sampler thread's first sample (a reader call stuck in a driver never
holds ``_start_lock`` longer). Engine detection
runs at startup in any case (so the heartbeat shows the installs) and
again every ``RESCAN_SECONDS``; each scan replaces an immutable tuple.
Dynamic reasons: zero supported installs, no ticked graphics card Unreal
can use (FR-CU-6, ``cards.unreal_cards``; the compute method plays no part,
C-23), no GPU memory reading
ever since the first sample (F6), a failed known-folder check
(FR-UE-27, ``isolation_state``; refreshed with each engine scan once the
farm profile is registered), and on Linux a slot's Zen in a state in which
Unreal may not start (UL-ZEN-2, ``zen_start.hold_reason``; found by a launch,
looked at again until it is gone).

Locks: ``_start_lock`` serializes startup (nothing else is taken while
it is held except leaf locks of the helpers); ``_lock`` is a leaf lock
guarding the fields below.
"""
import logging
import sys
import threading
import time
from typing import Optional, Tuple

from sethlans_worker_agent import config_unreal, unreal_share
from sethlans_worker_agent.cards import unreal_cards
from sethlans_worker_agent.gpu_memory import reader as gpu_reader
from sethlans_worker_agent.project_archive import owner_lock
from sethlans_worker_agent.unreal_executor import (
    cache_dir, detection, isolation_state, not_offered, symlink_policy, system_gate, system_table, vram,
    vulkan_refresh, zen_start)
from sethlans_worker_agent.unreal_executor.vram_sampler import VramSampler
from sethlans_worker_agent.utils import helper_process

logger = logging.getLogger(__name__)

REMOTE_SYMLINK_REASON = "remote symlink evaluation is enabled"
NO_INSTALL_REASON = detection.NO_INSTALL_REASON
NO_READING_REASON = "no GPU memory reading on this machine (see the worker log)"
NO_VRAM_REASON = f"{NO_READING_REASON}; SETHLANS_UNREAL_VRAM_MB overrides it"  # not on Linux (refused_setting)
FIRST_SAMPLE_DEADLINE_S = 12.0  # the 10 s nvidia-smi timeout plus 2 s (FR-GU-12)

_start_lock = threading.Lock()
_lock = threading.Lock()  # leaf lock
_started = False
_static_reason = ''
_last_reason = ''  # of the last status(), for the worker page
_prepared: Optional[cache_dir.PreparedCacheDir] = None
_sampler: Optional[VramSampler] = None
_installs: Tuple[detection.EngineInstall, ...] = ()
_scanned_at: Optional[float] = None
_scanning = False
_clock = time.monotonic


def _check_platform_and_config() -> str:
    try:
        if symlink_policy.remote_symlink_evaluation_enabled():
            return REMOTE_SYMLINK_REASON
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.error("Could not read the remote symlink evaluation policy: %s", exc)
        return REMOTE_SYMLINK_REASON
    try:
        unreal_share.configure(config_unreal.SHARE, config_unreal.SHARE_RECHECK_SECONDS,
                               config_unreal.SHARE_RECHECK_MAX_SECONDS,
                               config_unreal.SHARE_TIMEOUT_SECONDS)
    except ValueError as exc:
        return f"invalid SETHLANS_UNREAL_SHARE: {exc}"
    return ''


def _check_cache_dir() -> str:
    global _prepared
    try:
        prepared = cache_dir.prepare_cache_dir(config_unreal.CACHE_DIR)
    except cache_dir.CacheDirError as exc:
        return str(exc)
    except Exception as exc:  # noqa: BLE001 - fail closed, never crash the worker
        logger.exception("Unreal cache dir setup failed.")
        return f"cache dir setup failed ({type(exc).__name__})"
    if not owner_lock.acquire_for_process(prepared.path):
        return owner_lock.OWNER_LOCK_REASON
    try:  # marker and write test only while holding the owner lock (Sec S2)
        cache_dir.complete_cache_dir(prepared)
    except cache_dir.CacheDirError as exc:
        return str(exc)
    with _lock:
        _prepared = prepared
    return ''


def _start_threads() -> None:
    """Start the share check and the sampler; wait at most ``FIRST_SAMPLE_DEADLINE_S`` for its first sample (F6).

    The first sample runs on the sampler thread; a late one enables Unreal when it lands.
    """
    global _sampler
    unreal_share.start()
    vulkan_refresh.start(_prepared.path)  # Linux only: which cards may be offered
    sampler = VramSampler(lambda: vram.take_reading(config_unreal.VRAM_MB),
                          config_unreal.VRAM_SAMPLE_SECONDS)
    begun = time.monotonic()  # the sampler's clock
    sampler.start()
    with _lock:  # published before the wait so reset_for_tests can always stop it; status() waits for _started
        _sampler = sampler
    sampler.fresh(FIRST_SAMPLE_DEADLINE_S, deadline=begun + FIRST_SAMPLE_DEADLINE_S, requested_at=begun)
    vulkan_refresh.wait_for_first()


def startup() -> None:
    """Run the startup checks once (Unreal enabled only). Never raises."""
    global _started, _static_reason
    if not config_unreal.ENABLED:
        return
    with _start_lock:
        if _started:
            return
        try:
            reason = (system_gate.closed_reason() or system_gate.refused_setting() or _check_platform_and_config()
                      or _check_cache_dir())
            if not reason:
                _start_threads()
        except Exception as exc:  # noqa: BLE001 - fail closed
            logger.exception("Unreal startup failed.")
            reason = f"Unreal startup failed ({type(exc).__name__})"
        with _lock:
            _static_reason = reason
            _started = True
        if reason:
            logger.warning("Unreal rendering disabled: %s", reason)
        rescan(force=True)


def rescan(force: bool = False) -> Tuple[detection.EngineInstall, ...]:
    """Re-run detection when due (``RESCAN_SECONDS``); returns the current tuple."""
    global _installs, _scanned_at, _scanning
    with _lock:
        due = force or _scanned_at is None or _clock() - _scanned_at >= config_unreal.RESCAN_SECONDS
        if not due or _scanning:
            return _installs
        _scanning = True
    found = None
    try:
        found = () if system_gate.closed_reason() else tuple(
            detection.detect_engines(engine_paths=config_unreal.ENGINE_PATHS))
        # FR-UE-27: a no-op until the farm profile is registered. rescan() is already rate-limited
        # by _scanned_at, so the probe is forced here: one phase for both, and check_now()/register()
        # moving checked_at cannot double the probe period (Conc R2-M1). The probe (a child process,
        # at most 10 s) runs on whichever thread called rescan(): the heartbeat or the poll thread.
        isolation_state.refresh(force=True)
    except Exception:  # noqa: BLE001 - detection must not break the heartbeat
        logger.exception("Unreal engine detection or the known-folder refresh failed.")
    with _lock:
        _scanning = False
        _scanned_at = _clock()
        if found is not None:
            if found != _installs:
                logger.info("Unreal installs: %s", ', '.join(
                    f"{i.build or '?'} ({'supported' if i.supported else i.reason})" for i in found) or 'none')
            _installs = found
        return _installs


def installs() -> Tuple[detection.EngineInstall, ...]:
    return rescan()


def status(current: Tuple[detection.EngineInstall, ...]) -> Tuple[bool, str]:
    """``(enabled, disabled_reason)`` for the given installs."""
    global _last_reason
    enabled, reason = _status(current)
    with _lock:
        _last_reason = reason
    return enabled, reason


def last_reason() -> str:
    """The reason of the last ``status``, asked at least at every heartbeat; '' while Unreal is on.

    For the worker page: that is readable without the password and must start no check of its own."""
    with _lock:
        return _last_reason


def _status(current: Tuple[detection.EngineInstall, ...]) -> Tuple[bool, str]:
    with _lock:
        reason = _static_reason if _started else 'Unreal startup has not run'
        current_sampler = _sampler
    if reason:
        return False, reason
    if not any(install.supported for install in current):
        return False, detection.no_engine_reason(current)
    card_reason = unreal_cards.disabled_reason()  # FR-CU-6, before the memory reading's reason (O6)
    if card_reason:
        return False, card_reason
    if current_sampler is not None and current_sampler.never_succeeded():
        return False, NO_READING_REASON if system_table.current().vulkan_cards else NO_VRAM_REASON
    isolation_reason = isolation_state.reason()
    if isolation_reason:
        return False, isolation_reason
    zen_reason = zen_start.hold_reason()  # '' until a launch found the slot's Zen in a state it may not start in
    return (False, zen_reason) if zen_reason else (True, '')


def disable_until_restart(reason: str) -> None:
    """Disable Unreal for the rest of the process (e.g. FR-UE-11 survivors)."""
    global _static_reason
    with _lock:
        if not _static_reason:
            _static_reason = reason
    logger.error("Unreal rendering disabled until restart: %s", reason)


def static_reason() -> str:
    """The startup or ``disable_until_restart`` reason ('' while none applies)."""
    with _lock:
        return _static_reason if _started else 'Unreal startup has not run'


def sampler() -> Optional[VramSampler]:
    with _lock:
        return _sampler


def prepared_cache_dir() -> Optional[cache_dir.PreparedCacheDir]:
    with _lock:
        return _prepared


def reset_for_tests() -> None:
    """Forget all state and stop threads (test isolation only)."""
    global _started, _static_reason, _last_reason, _prepared, _sampler, _installs, _scanned_at, _scanning
    with _lock:
        old_sampler = _sampler
        _started, _static_reason, _last_reason, _prepared, _sampler = False, '', '', None, None
        _installs, _scanned_at, _scanning = (), None, False
    if old_sampler is not None and old_sampler.stop(timeout=5) is False:
        raise RuntimeError("the GPU memory sampler thread did not stop within 5 s")
    vulkan_refresh.reset_for_tests()
    gpu_reader.reset_for_tests()
    helper_process.reset_for_tests()
    vram.reset_for_tests()
    unreal_share.reset_for_tests()
    unreal_cards.reset_for_tests()
    isolation_state.reset_for_tests()
    zen_start.reset_for_tests()
    not_offered.reset_for_tests()
    owner_lock.release_for_process()
    recovery_gate = sys.modules.get('sethlans_worker_agent.unreal_executor.startup_recovery')  # imports this one
    if recovery_gate is not None:
        recovery_gate.reset_for_tests()
