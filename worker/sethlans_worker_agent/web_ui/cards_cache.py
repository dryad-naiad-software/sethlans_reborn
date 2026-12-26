# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The card probe shared by the worker's two card GETs (FR-CW-2, FR-CW-4).

``cached_probe()`` serves a probe that finished at most ``CACHE_SECONDS``
ago. At most one probe runs at a time, under ``_probe_lock``; a caller that
arrives while a probe runs waits for it and gets its result, so a probe
slower than ``CACHE_SECONDS`` (``system_profiler`` on macOS) is not run back
to back. A cached probe is also dropped when the Blender device cache it was
joined with has changed (the first detection finished, the agent adopted
another Blender, or a periodic check brought another list, #723), so the page
never shows "not checked" after the check is done. ``fresh_probe()`` always probes (the POSTs) and refreshes the
cache. ``report_probe()`` serves the heartbeat's card report from the same
cache with a longer age (one heartbeat interval), so the heartbeat probes at
most once per interval. ``cached_only_probe()`` serves the GPU memory
sampler thread: the cached probe or ``None``, never a probe or a wait.

``_probe_lock`` is a leaf: nothing else is taken while it is held except
what the probe itself takes (none of the worker's locks).
"""
import threading
import time
from typing import Optional, Tuple

from sethlans_worker_agent.web_ui import cards_view

CACHE_SECONDS = 5.0

_probe_lock = threading.Lock()
# (finished, Blender cache token, probe); under _probe_lock
_cache: Optional[Tuple[float, tuple, cards_view.Probe]] = None


def _blender_token() -> tuple:
    """The Blender lists as they are now: the startup list, its executable and the last trusted fresh list.

    The lists are kept by reference and compared with ``is``, so a replaced
    list is always seen as a change (no id reuse).
    """
    from sethlans_worker_agent import hardware_detection
    from sethlans_worker_agent.capacity import card_blender
    return hardware_detection._gpu_details_cache, hardware_detection._gpu_details_blender_exe, card_blender.last_fresh()


def _same_token(left: tuple, right: tuple) -> bool:
    return left[0] is right[0] and left[1] == right[1] and left[2] is right[2]


def _probe_locked() -> cards_view.Probe:
    """Run one probe and cache it; caller holds ``_probe_lock``."""
    global _cache
    token = _blender_token()  # before the probe: a change during it drops the result at the next call
    probe = cards_view.probe_now()
    _cache = (time.monotonic(), token, probe)
    return probe


def cached_probe() -> cards_view.Probe:
    """A probe at most ``CACHE_SECONDS`` old, or the one that was running when this caller arrived."""
    arrived = time.monotonic()
    with _probe_lock:
        if _cache is not None:
            finished, token, probe = _cache
            fresh = finished >= arrived or time.monotonic() - finished <= CACHE_SECONDS
            if fresh and _same_token(token, _blender_token()):
                return probe
        return _probe_locked()


def report_probe(max_age: float, probe_allowed: bool = True) -> Optional[cards_view.Probe]:
    """The probe for the heartbeat's card report (FR-CR-1): the cached one, else a new one.

    The cached probe is served while it is at most ``max_age`` old and was
    joined with the current Blender device cache. With ``probe_allowed``
    false (an Unreal render holds the machine, FR-CK-1) it is served
    whatever its age, and no probe ever runs: with nothing cached the answer
    is ``None`` and the heartbeat leaves its card report out (the manager
    keeps the last one).
    """
    with _probe_lock:
        if _cache is not None:
            finished, token, probe = _cache
            if not probe_allowed or (time.monotonic() - finished <= max_age and _same_token(token, _blender_token())):
                return probe
        if not probe_allowed:
            return None
        return _probe_locked()


def cached_only_probe() -> Optional[cards_view.Probe]:
    """The cached probe whatever its age; never probes and never waits (``None`` if none, or one is running)."""
    if not _probe_lock.acquire(blocking=False):
        return None
    try:
        return _cache[2] if _cache is not None else None
    finally:
        _probe_lock.release()


def fresh_probe() -> cards_view.Probe:
    """A new probe (for a save), which also refreshes the cache."""
    with _probe_lock:
        return _probe_locked()


def reset_for_tests() -> None:
    """Forget the cached probe. Test-only hook."""
    global _cache
    with _probe_lock:
        _cache = None
