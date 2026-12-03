# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Windows Job Objects through ``ctypes`` (issue #108; Blender scenes SC-RD-2).

A Job always has ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``: when its last
handle closes (``close_job``, or the kernel at process exit) every process
in it is killed. ``create_job(process_memory_limit=...)`` adds
``JOB_OBJECT_LIMIT_PROCESS_MEMORY``: each member's committed memory is
capped at that many bytes, and an allocation past it fails (Python raises
``MemoryError``); the member is not killed.

Public API: ``create_job``, ``assign_process``, ``close_job``. Every
function is best effort: a failure is logged and reported by the return
value, never raised. On other systems ``create_job`` returns ``None`` and
the others do nothing. The raw Win32 calls are module-level seams so
tests can replace them without ``ctypes``; their names are the Win32
names (kernel32: ``CreateJobObjectW``, ``SetInformationJobObject``,
``AssignProcessToJobObject``, ``OpenProcess``, ``CloseHandle``).
``extended_limit_type`` is shared with ``shared.win_job_check``.
"""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)

JobHandle = int
"""A Job Object's raw Win32 ``HANDLE``."""

# winnt.h
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x0100
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9  # JobObjectExtendedLimitInformation
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100


def _kernel32():
    import ctypes
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _CreateJobObjectW():
    """An unnamed Job Object: a HANDLE (int), or 0/None on failure."""
    import ctypes
    from ctypes import wintypes
    fn = _kernel32().CreateJobObjectW
    fn.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    fn.restype = wintypes.HANDLE
    return fn(None, None)


def extended_limit_type():
    """``JOBOBJECT_EXTENDED_LIMIT_INFORMATION`` (winnt.h) as a ctypes structure."""
    import ctypes
    from ctypes import wintypes

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_void_p),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimit),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    return _ExtendedLimit


def _SetInformationJobObject(handle, flags: int, process_memory_limit: int = 0) -> int:
    """Set the Job's ``LimitFlags`` (and ``ProcessMemoryLimit``); a BOOL (1/0)."""
    import ctypes
    from ctypes import wintypes
    fn = _kernel32().SetInformationJobObject
    fn.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    fn.restype = wintypes.BOOL
    info = extended_limit_type()()
    info.BasicLimitInformation.LimitFlags = flags
    info.ProcessMemoryLimit = process_memory_limit
    return fn(handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS, ctypes.byref(info), ctypes.sizeof(info))


def _AssignProcessToJobObject(job_handle, proc_handle: int) -> int:
    """Put the process behind ``proc_handle`` in the Job; a BOOL (1/0)."""
    from ctypes import wintypes
    fn = _kernel32().AssignProcessToJobObject
    fn.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    fn.restype = wintypes.BOOL
    return fn(job_handle, proc_handle)


def _OpenProcess(pid: int):
    """A handle to ``pid`` with the rights ``AssignProcessToJobObject`` needs, or 0/None."""
    from ctypes import wintypes
    fn = _kernel32().OpenProcess
    fn.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    fn.restype = wintypes.HANDLE
    return fn(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)


def _CloseHandle(handle) -> int:
    from ctypes import wintypes
    fn = _kernel32().CloseHandle
    fn.argtypes = [wintypes.HANDLE]
    fn.restype = wintypes.BOOL
    return fn(handle)


def _close_quietly(handle) -> None:
    try:
        _CloseHandle(handle)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("CloseHandle raised (%s).", exc)


def _set_limits(handle, flags: int, process_memory_limit: int) -> bool:
    try:
        ok = _SetInformationJobObject(handle, flags, process_memory_limit)
    except Exception as exc:
        logger.warning("SetInformationJobObject raised (%s); no Job Object.", exc)
        return False
    if not ok:
        logger.warning("SetInformationJobObject returned 0; no Job Object.")
    return bool(ok)


def create_job(process_memory_limit: int | None = None) -> JobHandle | None:
    """A new Job with KILL_ON_JOB_CLOSE (and the per-process memory limit, in bytes).

    ``None`` on other systems, or when Windows refuses; both are logged.
    """
    if sys.platform != "win32":
        logger.debug("No Job Object on %s.", sys.platform)
        return None
    if process_memory_limit is not None and process_memory_limit <= 0:
        raise ValueError("process_memory_limit must be a positive number of bytes")
    flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if process_memory_limit is not None:
        flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY
    try:
        handle = _CreateJobObjectW()
    except Exception as exc:
        logger.warning("CreateJobObjectW raised (%s); no Job Object.", exc)
        return None
    if not handle:
        logger.warning("CreateJobObjectW returned NULL; no Job Object.")
        return None
    if not _set_limits(handle, flags, process_memory_limit or 0):
        _close_quietly(handle)
        return None
    return handle


def _process_handle(pid_or_handle) -> tuple[int | None, bool]:
    """``(handle, opened_here)``: a ``Popen``'s own handle, or one opened for an int pid."""
    if isinstance(pid_or_handle, int):
        try:
            handle = _OpenProcess(pid_or_handle)
        except Exception as exc:
            logger.warning("OpenProcess raised (%s); not put in the Job Object.", exc)
            return None, False
        if not handle:
            logger.warning("OpenProcess returned NULL; not put in the Job Object.")
            return None, False
        return handle, True
    try:
        # Popen._handle is a _winapi.Handle on Windows; int() gives the raw HANDLE.
        return int(pid_or_handle._handle), False
    except Exception as exc:
        logger.warning("Cannot read the process handle (%s); not put in the Job Object.", exc)
        return None, False


def assign_process(job: JobHandle | None, pid_or_handle) -> bool:
    """Put a process in ``job``: a ``subprocess.Popen`` (its handle) or an ``int`` pid.

    ``True`` when Windows accepted it; ``False`` (logged) otherwise, and
    always on other systems or for a ``None`` job.
    """
    if job is None or sys.platform != "win32":
        return False
    handle, opened = _process_handle(pid_or_handle)
    if handle is None:
        return False
    try:
        ok = _AssignProcessToJobObject(job, handle)
    except Exception as exc:
        logger.warning("AssignProcessToJobObject raised (%s).", exc)
        ok = 0
    else:
        if not ok:
            logger.warning("AssignProcessToJobObject returned 0.")
    finally:
        if opened:
            _close_quietly(handle)
    return bool(ok)


def close_job(job: JobHandle | None) -> None:
    """Close the Job's handle: with KILL_ON_JOB_CLOSE this kills every member."""
    if job is None or sys.platform != "win32":
        return
    _close_quietly(job)
