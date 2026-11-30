# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make one module's file system calls raise, leaving the real ``os`` alone (issue #408).

Patching the real ``os`` module broke other threads and pytest's own
failure reporting (``linecache`` calls ``os.stat``). Only the module's
own names are replaced here: its ``os`` (and ``os.path``) and its ``open``.
"""
import os

# Names in ``os`` / ``os.path`` that reach the disk; lexical ones (join, normcase, abspath, environ...) pass.
FILE_SYSTEM_CALLS = frozenset({
    'stat', 'lstat', 'open', 'scandir', 'listdir', 'access',
    'realpath', 'exists', 'lexists', 'isfile', 'isdir', 'islink', 'isjunction', 'getsize', 'samefile',
})


def file_system_touched(*args, **kwargs):
    raise AssertionError('filesystem touched')


class _NoFileSystem:
    """Stands in for ``os`` (and its ``os.path``) inside one module."""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name in FILE_SYSTEM_CALLS:
            return file_system_touched
        value = getattr(self._real, name)
        return _NoFileSystem(value) if name == 'path' else value


def block_file_system(monkeypatch, module) -> None:
    """``module``'s ``os`` file system calls and its ``open`` raise ``AssertionError('filesystem touched')``."""
    monkeypatch.setattr(module, 'os', _NoFileSystem(os))
    monkeypatch.setattr(module, 'open', file_system_touched, raising=False)
