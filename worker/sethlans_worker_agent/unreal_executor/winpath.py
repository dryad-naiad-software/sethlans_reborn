# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Platform-independent handling of the path strings given to Unreal.

The paths the worker builds into UE command lines and environments, and the
image paths it compares, are Windows paths on a Windows worker and POSIX
paths elsewhere. A drive-letter path (``D:\\uecache``, ``C:/UE/...``) is
therefore joined, normalized and case-folded with ``ntpath`` on **every**
platform, so the results (and the unit tests' golden values) are identical
on the Linux and macOS CI runners. In the same way a path that starts with
one ``/`` is handled with ``posixpath`` everywhere. Any other path (a UNC
path, a relative one) uses ``os.path``.

Real filesystem calls (``os.stat``, ``lstat``, ...) never go through here.
"""
import ntpath
import os
import posixpath
import re

_WIN_DRIVE = re.compile(r'^[A-Za-z]:[\\/]', re.ASCII)


def is_windows_style(path) -> bool:
    """True for a drive-letter path such as ``D:\\uecache`` or ``C:/UE``."""
    return bool(_WIN_DRIVE.match(str(path)))


def module_for(path):
    """``ntpath`` for a drive-letter path, ``posixpath`` for ``/...``, else ``os.path``."""
    if is_windows_style(path):
        return ntpath
    text = str(path)
    return posixpath if text.startswith('/') and not text.startswith('//') else os.path


def join(base, *parts) -> str:
    text = str(base)
    return module_for(text).join(text, *parts)


def normpath(path) -> str:
    text = str(path)
    return module_for(text).normpath(text)


def normcase(path) -> str:
    """Case-fold (and, for a Windows path, unify separators) with the path's own flavour."""
    text = str(path)
    return module_for(text).normcase(text)
