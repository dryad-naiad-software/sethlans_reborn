# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Deleting a read-only hard link without touching its twins (Blender scenes
SC-WK-4 step 2).

A scene entry's files are read-only, and a work copy holds hard links to
them. The read-only attribute belongs to the file, so to every link: on
Windows, clearing it to delete one link would make the cached original
writable too. ``unlink_ignore_readonly`` deletes one name and never
changes the attribute:

* **Windows:** the link is opened with ``DELETE`` access (without following
  a reparse point) and ``SetFileInformationByHandle(FileDispositionInfoEx)``
  marks it with ``FILE_DISPOSITION_FLAG_DELETE |
  FILE_DISPOSITION_FLAG_POSIX_SEMANTICS |
  FILE_DISPOSITION_FLAG_IGNORE_READONLY_ATTRIBUTE`` (0x13). This needs
  Windows 10 1809 or newer and NTFS; it fails elsewhere.
* **POSIX:** a plain ``unlink``, which needs only the folder's write
  permission.

``link_delete_works(folder)`` runs that sequence once on a scratch file
(read-only original, hard link, delete the link, original still there and
still read-only); the scene cache uses copy mode for whole work copies
when it fails.

Verified (spec "Verified External API Names"): ``SetFileInformationByHandle``
with ``FileDispositionInfoEx`` (21) and flags 0x13 removes a read-only hard
link on NTFS; without 0x10 it fails with error 5.
"""
import os
import stat
import sys
import uuid

FILE_DISPOSITION_INFO_EX_CLASS = 21  # FILE_INFO_BY_HANDLE_CLASS.FileDispositionInfoEx
DISPOSITION_FLAGS = 0x1 | 0x2 | 0x10  # DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE
_DELETE_ACCESS = 0x00010000
_SHARE_ALL = 0x1 | 0x2 | 0x4  # FILE_SHARE_READ | WRITE | DELETE
_OPEN_EXISTING = 3
_OPEN_REPARSE_POINT = 0x00200000  # FILE_FLAG_OPEN_REPARSE_POINT: the link itself, never its target
_BACKUP_SEMANTICS = 0x02000000    # FILE_FLAG_BACKUP_SEMANTICS: also opens a directory link


def _windows_unlink(path: str) -> None:
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
    kernel32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                    wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateFileW(path, _DELETE_ACCESS, _SHARE_ALL, None, _OPEN_EXISTING,
                                  _OPEN_REPARSE_POINT | _BACKUP_SEMANTICS, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        error = ctypes.get_last_error()
        raise ctypes.WinError(error)
    try:
        flags = wintypes.DWORD(DISPOSITION_FLAGS)  # FILE_DISPOSITION_INFO_EX is one DWORD: Flags
        if not kernel32.SetFileInformationByHandle(handle, FILE_DISPOSITION_INFO_EX_CLASS, ctypes.byref(flags),
                                                   ctypes.sizeof(flags)):
            error = ctypes.get_last_error()
            raise ctypes.WinError(error)
    finally:
        kernel32.CloseHandle(handle)


def unlink_ignore_readonly(path) -> None:
    """Delete the name ``path`` without changing any attribute; raises ``OSError``."""
    text = os.fspath(path)
    if sys.platform == 'win32':
        _windows_unlink(text)
    else:
        os.unlink(text)


def delete_read_only(target: str) -> bool:
    """Delete a name a plain unlink refused; True when it is gone.

    First ``unlink_ignore_readonly``, which never changes the attribute the
    file's links share. Failing that, only a regular file with a **single
    link** has its read-only attribute cleared and is deleted: no other
    name can see that change (an evicted scene entry's files).
    """
    try:
        unlink_ignore_readonly(target)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        if sys.platform != 'win32':  # POSIX: the folder's permission decides; the file's mode cannot help
            return False
    try:
        st = os.lstat(target)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and is_read_only(st):
            os.chmod(target, stat.S_IREAD | stat.S_IWRITE)
            os.unlink(target)
            return True
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def delete_read_only_dir(target: str) -> bool:
    """Windows: delete an empty folder a plain rmdir refused; True when it is gone.

    As ``delete_read_only``: first ``unlink_ignore_readonly``, which changes
    no attribute and takes a link as the link itself. Failing that, a real
    read-only folder (looked at again right before the change) has its
    attribute cleared and is removed; if that fails too it is put back.
    Neither chmod follows a link.
    """
    try:
        unlink_ignore_readonly(target)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        pass
    try:
        st = os.lstat(target)
        attrs = st.st_file_attributes
        if (attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT or not stat.S_ISDIR(st.st_mode)
                or not attrs & stat.FILE_ATTRIBUTE_READONLY):
            return False
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE, follow_symlinks=False)
        try:
            os.rmdir(target)
        except OSError:
            os.chmod(target, stat.S_IREAD, follow_symlinks=False)
            raise
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def is_read_only(st: os.stat_result) -> bool:
    """No write bit (Windows maps the read-only attribute to mode 0o444)."""
    return not (st.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def _clear(path: str) -> None:
    try:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        os.unlink(path)
    except OSError:
        pass


def link_delete_works(folder, long_path=lambda p: p) -> bool:
    """Read-only file, hard link, delete the link: True when the original is intact and still read-only."""
    original = os.path.join(os.fspath(folder), f".link-probe-{uuid.uuid4().hex[:12]}")
    link = original + '.link'
    try:
        with open(long_path(original), 'xb') as handle:
            handle.write(b'probe')
        os.chmod(long_path(original), stat.S_IREAD)
        os.link(long_path(original), long_path(link))
        unlink_ignore_readonly(long_path(link))
        st = os.lstat(long_path(original))
        return not os.path.lexists(long_path(link)) and is_read_only(st) and st.st_nlink == 1
    except OSError:
        return False
    finally:
        for path in (link, original):
            if os.path.lexists(long_path(path)):
                _clear(long_path(path))
