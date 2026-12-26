# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Uncached Blender GPU detection for the periodic card check.

``detect_physical_gpus_now()`` returns the ordered (Blender device id,
backend type) pair of every physical card (#239; see gpu_list.py). It runs
with the Blender that produced the cached list. When the version sync has
removed it, another installed Blender is used (newest first, the same series
first); when that one still offers every card of the profile it is adopted
as the detection Blender (``adopt_detection_executable``, #253). The same
happens when it is still there but failed ``MAX_FAILED_CHECKS`` checks in a
row, so a broken install does not block every later check (#255); a fallback
that keeps failing is passed over the same way.

When the check runs (periodically, and early after a failed GPU device
check) is decided in recheck.py; what it does with the result (card states,
alerts, per-job stops, rebuild) in card_check.py. A hardware change no
longer ends the worker process (FR-CL-6).
"""
import logging
import os
from typing import List, Optional, Set, Tuple

from sethlans_worker_agent import gpu_probe
from sethlans_worker_agent.tool_manager import installed_version_of, tool_manager_instance

logger = logging.getLogger(__name__)

# What ``WorkerCapacity.assert_gpu_list_unchanged`` returns when the OS probe
# or the fresh detection failed ("try again later"): a re-check request it
# answered stays pending (recheck.run_gpu_list_check).
DETECTION_FAILED = 'detection_failed'

# Failed checks in a row with one Blender before the next check asks another one.
MAX_FAILED_CHECKS = 3

# What was logged once: the switch from the remembered Blender to a fallback
# (the two executables), or the remembered one when no usable Blender was
# found. Read and written only by the agent-loop thread (the drift check's
# only caller). _NOT_WARNED (not None) means "nothing logged", so a missing
# record (None) is reported too.
_NOT_WARNED = object()
_fallback_logged: object = _NOT_WARNED
_missing_exe_warned: object = _NOT_WARNED
# Another installed Blender the last detection ran with because the remembered
# one is gone or keeps failing; adopted when its list matches the list in use.
_fallback_exe: Optional[str] = None
# The Blender whose checks fail now and how many failed in a row, and those that
# reached MAX_FAILED_CHECKS. A detection that works clears both (agent-loop thread only).
_failing: Tuple[Optional[str], int] = (None, 0)
_passed_over: Set[str] = set()


def reset_missing_executable_warning() -> None:
    """Forget the once-only logs, the fallback and the counted failures. Test-only hook."""
    global _missing_exe_warned, _fallback_logged, _fallback_exe
    _missing_exe_warned = _fallback_logged = _NOT_WARNED
    _fallback_exe = None
    _note_success()


def _note_failure(executable: str) -> None:
    """Count a failed detection; the last of ``MAX_FAILED_CHECKS`` in a row passes ``executable`` over."""
    global _failing
    count = _failing[1] + 1 if _failing[0] == executable else 1
    _failing = (executable, count)
    if count >= MAX_FAILED_CHECKS:
        _passed_over.add(executable)
        _failing = (None, 0)


def _note_success() -> None:
    global _failing
    _failing = (None, 0)
    _passed_over.clear()


def _choose_fallback_blender(remembered_version) -> Optional[str]:
    """An installed Blender to detect with, not passed over: the remembered series first, then the newest."""
    for _version, executable in tool_manager_instance.usable_blenders(series_first=remembered_version):
        if executable not in _passed_over:
            return executable
    return None


def _choose(remembered: Optional[str]) -> Optional[str]:
    """The remembered Blender when it is there and not passed over, else a fallback, else None."""
    if remembered and os.path.isfile(remembered) and remembered not in _passed_over:
        return remembered
    return _choose_fallback_blender(installed_version_of(remembered))


def _detection_executable() -> Optional[str]:
    """Return the Blender to run the fresh detection with, or None (skip).

    Normally the Blender that produced the cached GPU list: another version
    can report a card under another id or backend, which would read as a
    false GPU change. When that one is gone (the version sync removes old
    versions) or keeps failing, a fallback is chosen; if its list matches the
    list in use, ``adopt_detection_executable`` makes it the remembered one
    (#253, #255). When every installed Blender was passed over, all of them
    count again. Without a usable Blender: None, "try again later".
    Read and written by the agent-loop thread only (the check's only caller).
    """
    global _missing_exe_warned, _fallback_logged, _fallback_exe
    from sethlans_worker_agent import hardware_detection
    _fallback_exe = None
    exe = hardware_detection._gpu_details_blender_exe
    chosen = _choose(exe)
    if chosen is None and _passed_over:
        _passed_over.clear()
        chosen = _choose(exe)
    if chosen is None:
        if _missing_exe_warned != exe:
            logger.warning("detect_physical_gpus_now: no usable Blender installation found to detect the GPUs "
                           "with (the one that produced the list in use was %s); skipping drift check.", ascii(exe))
            _missing_exe_warned = exe
        return None
    if chosen == exe:
        _missing_exe_warned = _fallback_logged = _NOT_WARNED
        return exe
    if _fallback_logged != (exe, chosen):
        if exe is None:
            logger.info("No Blender could list the GPUs so far; detecting with %s.", ascii(chosen))
        else:
            logger.info("The Blender that produced the GPU list in use (%s) %s; detecting with %s.", ascii(exe),
                        'keeps failing' if os.path.isfile(exe) else 'is no longer installed', ascii(chosen))
        _fallback_logged = (exe, chosen)
    _fallback_exe = chosen
    return chosen


def fallback_detection_executable() -> Optional[str]:
    """The other installed Blender the last detection ran with (not the remembered one), or None."""
    return _fallback_exe


def adopt_detection_executable() -> None:
    """Remember the fallback Blender of the last detection; it matched the list in use."""
    global _fallback_exe, _missing_exe_warned, _fallback_logged
    if _fallback_exe is None:
        return
    from sethlans_worker_agent import hardware_detection
    with hardware_detection._gpu_details_lock:
        hardware_detection._gpu_details_blender_exe = _fallback_exe
    logger.info("GPU check: %s reports the same GPU list; using it for the check from now on.",
                ascii(_fallback_exe))
    _fallback_exe = None
    _missing_exe_warned = _fallback_logged = _NOT_WARNED


def detect_physical_gpus_now() -> Optional[List[Tuple[object, object]]]:
    """Uncached GPU list for drift detection.

    Spawns a fresh Blender detection subprocess via detect_gpus.py, using
    the Blender executable that produced the cached list in use (or, once
    it is gone or keeps failing, another installed one; see
    ``_detection_executable``; one attempt per call), and
    returns one (Blender device id, backend type) pair per preferred
    physical card, in the order ``_filter_preferred_gpus`` returns them.
    MUST NOT consult or update hardware_detection module caches
    (_gpu_devices_cache, _gpu_details_cache). Costs ~5-15 seconds per
    call; FR-23 governs how often the drift check may invoke it.

    Return value semantics:
      * a list (possibly empty) — successful detection.
      * ``None`` — the detection failed (no Blender installed, or
        ``gpu_probe.GpuDetectionError``).
        Callers MUST treat this as "skip this check, try again later"
        and NOT as "no GPUs detected." A subprocess hiccup must not
        trigger a false drift event.
    """
    from sethlans_worker_agent.capacity.gpu_list import gpu_identity
    # Imported lazily to avoid a circular import at package load time.
    from sethlans_worker_agent.hardware_detection import _filter_preferred_gpus

    blender_exe = _detection_executable()
    if not blender_exe:
        return None

    try:
        raw_devices = gpu_probe.detect(blender_exe)
    except gpu_probe.GpuDetectionError as exc:
        _note_failure(blender_exe)
        logger.warning("detect_physical_gpus_now: detection with %s failed (%s); skipping drift check.",
                       ascii(blender_exe), exc)
        return None
    _note_success()
    return gpu_identity(_filter_preferred_gpus(raw_devices))
