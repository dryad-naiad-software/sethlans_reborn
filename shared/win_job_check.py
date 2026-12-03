# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Is a Job Object's memory limit in force on this process? (Windows; Blender
scenes SC-RD-2, security review M1.)

The scene reader's child asks this after its request arrives, because the
parent puts it in the Job before it writes the request.
``memory_limit_in_force(limit)`` is ``True`` only when:

1. the process is in a Job (``IsProcessInJob`` on ``GetCurrentProcess``),
   and
2. either its own Job (``QueryInformationJobObject`` with a NULL handle,
   ``JobObjectExtendedLimitInformation``) has
   ``JOB_OBJECT_LIMIT_PROCESS_MEMORY`` with a ``ProcessMemoryLimit`` of
   at most ``limit``, or the limit's effect is seen: committing ``limit``
   bytes (``VirtualAlloc`` with ``MEM_RESERVE | MEM_COMMIT``) fails with
   ``ERROR_COMMITMENT_LIMIT`` while ``GlobalMemoryStatusEx`` shows the
   system could still commit twice that.

The effect check is needed for nested Jobs, whose outer limits the query
does not show. A venv's ``python.exe`` is a launcher that puts the real
interpreter in a Job of its own. From source, that Job is nested inside
the reader's Job: the reader's limit applies, but the query sees only the
launcher's Job. Measured on Windows 11 with Python 3.14.10: the launcher's
Job had flags ``0x3000`` and no memory limit, and the reader's 1 GiB limit
still turned a 1 GiB commit into error 1455. A commit that succeeds is
released at once.

Every failure (no Job, a refused query, any other error) gives ``False``;
on other systems the answer is always ``False``. The Win32 calls are
module-level seams named after their kernel32 functions.
"""

from __future__ import annotations

import logging
import sys

from shared.win_job import JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS, JOB_OBJECT_LIMIT_PROCESS_MEMORY, extended_limit_type

logger = logging.getLogger(__name__)

ERROR_COMMITMENT_LIMIT = 1455  # winerror.h; also what a Job's ProcessMemoryLimit gives
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04


def _kernel32():
    import ctypes
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _IsProcessInJob() -> bool:
    """``IsProcessInJob(GetCurrentProcess(), NULL, &result)``; ``OSError`` when the call fails."""
    import ctypes
    from ctypes import wintypes
    kernel32 = _kernel32()
    current = kernel32.GetCurrentProcess
    current.argtypes = []
    current.restype = wintypes.HANDLE
    fn = kernel32.IsProcessInJob
    fn.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    fn.restype = wintypes.BOOL
    result = wintypes.BOOL(0)
    if not fn(current(), None, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(result.value)


def _QueryInformationJobObject() -> tuple[int, int]:
    """``(LimitFlags, ProcessMemoryLimit)`` of this process's own (innermost) Job; ``OSError`` when refused."""
    import ctypes
    from ctypes import wintypes
    fn = _kernel32().QueryInformationJobObject
    fn.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    fn.restype = wintypes.BOOL
    info = extended_limit_type()()
    if not fn(None, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS, ctypes.byref(info), ctypes.sizeof(info), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(info.BasicLimitInformation.LimitFlags), int(info.ProcessMemoryLimit)


def _VirtualAlloc(size: int) -> tuple[int | None, int]:
    """Reserve and commit ``size`` bytes: ``(address or None, GetLastError)``."""
    import ctypes
    from ctypes import wintypes
    fn = _kernel32().VirtualAlloc
    fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
    fn.restype = ctypes.c_void_p
    address = fn(None, size, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE)
    return address, ctypes.get_last_error()


def _VirtualFree(address: int) -> int:
    """Release a region ``_VirtualAlloc`` gave; a BOOL (1/0)."""
    import ctypes
    from ctypes import wintypes
    fn = _kernel32().VirtualFree
    fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
    fn.restype = wintypes.BOOL
    return fn(address, 0, MEM_RELEASE)


def _GlobalMemoryStatusEx() -> int:
    """``ullAvailPageFile``: the bytes the system could still commit; ``OSError`` when refused."""
    import ctypes
    from ctypes import wintypes

    class _MemoryStatusEx(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
            (name, ctypes.c_uint64) for name in (
                "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]

    fn = _kernel32().GlobalMemoryStatusEx
    fn.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
    fn.restype = wintypes.BOOL
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(status)
    if not fn(ctypes.byref(status)):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(status.ullAvailPageFile)


def _commit_is_refused(limit: int) -> bool:
    """The limit's effect: ``limit`` bytes cannot be committed although the system has room for them."""
    if _GlobalMemoryStatusEx() <= 2 * limit:
        return False  # the system itself might refuse: that proves nothing about a Job
    address, error = _VirtualAlloc(limit)
    if address:
        _VirtualFree(address)
        return False
    return error == ERROR_COMMITMENT_LIMIT


def memory_limit_in_force(limit: int) -> bool:
    """``True`` when a Job's per-process memory limit of at most about ``limit`` bytes holds this process."""
    if sys.platform != "win32":
        return False
    try:
        if not _IsProcessInJob():
            return False
        flags, own_limit = _QueryInformationJobObject()
        if flags & JOB_OBJECT_LIMIT_PROCESS_MEMORY and 0 < own_limit <= limit:
            return True
        return _commit_is_refused(limit)
    except Exception as exc:
        logger.warning("Cannot check this process's Job Object (%s).", type(exc).__name__)
        return False
