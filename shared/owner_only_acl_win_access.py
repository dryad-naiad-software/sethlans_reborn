# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Who may use a Windows file: its owner and every ACE with its access mask (ctypes only).

The ACE layout and the loaded DLLs come from ``shared.owner_only_acl_win``
(``_read_ace_entries``, ``_api``); like that module, this one loads
``ctypes``, ``msvcrt`` and the DLLs only inside its functions, so it imports
cleanly on every platform. Used by ``shared.answers_trust`` (FR-UA-3).

* :func:`read_access` reads by name (a link or junction at the path is
  read itself, never its target).
* :func:`open_read_no_follow` opens a file for reading without following a
  link or junction at its path (``FILE_FLAG_OPEN_REPARSE_POINT``), so the
  caller can refuse one by the opened file's own attributes.
* :func:`read_access_fd` reads the file open on a descriptor, so the file
  checked is the file read.
"""
import os
from typing import List, Optional, Tuple

from shared import owner_only_acl_win as _win

AccessAce = _win.AccessAce

_OPEN_EXISTING = 3
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
# A named pipe at the path gets only an identification-level token of ours, never impersonation.
_SECURITY_SQOS_PRESENT = 0x00100000
_SECURITY_IDENTIFICATION = 0x00010000  # SecurityIdentification << 16
_OPEN_FLAGS = _FILE_FLAG_OPEN_REPARSE_POINT | _SECURITY_SQOS_PRESENT | _SECURITY_IDENTIFICATION
_INFO = _win._OWNER_SECURITY_INFORMATION | _win._DACL_SECURITY_INFORMATION


def _owner_and_entries(api, code: int, what: str, powner, pdacl, psd):
    if code != 0:
        raise OSError(code, f"{what} failed (Windows error {code})")
    try:
        owner = _win._sid_to_string(api, powner) if powner.value else ''
        return owner, (_win._read_ace_entries(api, pdacl) if pdacl.value else None)
    finally:
        api['kernel32'].LocalFree(psd)


def read_access(path: str) -> Tuple[str, Optional[List[AccessAce]]]:
    """Return ``(owner_sid, entries)`` of ``path``; ``entries`` is None for a NULL DACL.

    Each entry is ``(ace_type, ace_flags, mask, sid)``; ``sid`` is ``''``
    for every type but ACCESS_ALLOWED and ACCESS_ALLOWED_CALLBACK.
    Read by name (``GetNamedSecurityInfoW``).
    """
    api = _win._api()
    ctypes = api['ctypes']
    powner, pdacl, psd = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    code = api['advapi32'].GetNamedSecurityInfoW(
        path, _win._SE_FILE_OBJECT, _INFO, ctypes.byref(powner), None, ctypes.byref(pdacl), None,
        ctypes.byref(psd))
    return _owner_and_entries(api, code, 'GetNamedSecurityInfoW', powner, pdacl, psd)


def read_access_fd(fd: int) -> Tuple[str, Optional[List[AccessAce]]]:
    """:func:`read_access` for the file open on C runtime descriptor ``fd``.

    ``GetSecurityInfo`` on the descriptor's handle, which needs
    ``READ_CONTROL`` (part of every ``GENERIC_READ`` open).
    """
    import msvcrt
    api = _win._api()
    ctypes = api['ctypes']
    powner, pdacl, psd = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    code = api['advapi32'].GetSecurityInfo(
        msvcrt.get_osfhandle(fd), _win._SE_FILE_OBJECT, _INFO, ctypes.byref(powner), None,
        ctypes.byref(pdacl), None, ctypes.byref(psd))
    return _owner_and_entries(api, code, 'GetSecurityInfo', powner, pdacl, psd)


def open_read_no_follow(path: str) -> int:
    """Open an existing file read-only, never through a link; return a C runtime fd.

    ``CreateFileW`` with ``FILE_FLAG_OPEN_REPARSE_POINT`` (and
    ``SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION``): a symbolic link,
    junction or other reparse point at ``path`` is opened itself, so its
    descriptor's ``st_file_attributes`` carry ``FILE_ATTRIBUTE_REPARSE_POINT``.
    Others may read and write the file meanwhile (as ``os.open`` allows).
    Raises ``OSError`` (``FileNotFoundError`` for a missing file).
    """
    import msvcrt
    api = _win._api()
    handle = api['kernel32'].CreateFileW(path, _win._GENERIC_READ, _win._FILE_SHARE_READ | _win._FILE_SHARE_WRITE,
                                         None, _OPEN_EXISTING, _OPEN_FLAGS, None)
    if handle is None or handle == _win._INVALID_HANDLE_VALUE:
        code = api['ctypes'].get_last_error()
        raise OSError(0, f"CreateFileW failed (Windows error {code})", path, code)
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        api['kernel32'].CloseHandle(handle)
        raise
