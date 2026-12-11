# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The share folder the zip is written into, without ever following a link (UP-ZIP-3).

``open_target(share_folder, upload_relpath)`` returns a target for the upload folder
``<share folder>/<upload_relpath>``.  The share folder itself is the artist's choice (a mount point
may be a link) and is opened as given; every folder below it is checked:

- POSIX (``PosixTarget``): each level is opened with ``O_DIRECTORY | O_NOFOLLOW`` through the parent's
  file descriptor (``dir_fd``), a missing level is made with ``mkdir(dir_fd=)`` and opened the same
  way, and every file operation goes through the upload folder's descriptor, so a folder swapped for
  a link after the check cannot redirect a write.
- Windows (``PathTarget``): no ``dir_fd``; every level is ``lstat``ed (links and name-surrogate
  reparse points refused) before it is used and again after a ``mkdir``.

Both give the same operations on the names inside the upload folder: ``create_part`` (``O_EXCL``),
``open_read``, ``unlink`` and ``publish`` (a rename that fails when the target exists, or a hard link
and unlink on POSIX).  Standard library only.
"""

import errno
import os
import stat

from . import paths
from .errors import AddonError

NOT_A_FOLDER_TEXT = ("The folder '{name}' in the share is a link or not a folder; "
                     "the farm needs a real folder there.")
NO_SHARE_TEXT = "The share folder cannot be opened."
FILE_MODE = 0o644
_BINARY = getattr(os, 'O_BINARY', 0)
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_NO_LINKS = (errno.EPERM, errno.ENOTSUP, getattr(errno, 'EOPNOTSUPP', errno.ENOTSUP))
_NOT_FOLDER = (errno.ELOOP, errno.ENOTDIR)


def _components(upload_relpath):
    return [part for part in upload_relpath.split('/') if part]


def _make(name, **kwargs):
    """``mkdir``; a folder another send made a moment ago is fine (it is checked as any other)."""
    try:
        os.mkdir(name, **kwargs)
    except FileExistsError:
        pass


class PathTarget:
    """The Windows target: ``lstat`` checks of every level."""

    def __init__(self, share_folder, upload_relpath):
        try:
            if not stat.S_ISDIR(os.stat(share_folder).st_mode):
                raise AddonError(NO_SHARE_TEXT)
        except OSError:
            raise AddonError(NO_SHARE_TEXT) from None
        self.folder = share_folder
        for name in _components(upload_relpath):
            self.folder = os.path.join(self.folder, name)
            self._level(name)

    def _level(self, name):
        try:
            info = os.lstat(self.folder)
        except FileNotFoundError:
            _make(self.folder)
            info = os.lstat(self.folder)
        if paths.is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise AddonError(NOT_A_FOLDER_TEXT.format(name=name))

    def part_path(self, name):
        return os.path.join(self.folder, name)

    def create_part(self, name):
        return os.open(self.part_path(name), os.O_CREAT | os.O_EXCL | os.O_WRONLY | _BINARY, FILE_MODE)

    def open_read(self, name):
        return os.open(self.part_path(name), os.O_RDONLY | _BINARY)

    def unlink(self, name):
        os.unlink(self.part_path(name))

    def publish(self, part, final):
        """Rename ``part`` to ``final``; fails when ``final`` exists."""
        os.rename(self.part_path(part), self.part_path(final))

    def close(self):
        pass


class PosixTarget:
    """The POSIX target: every level opened through its parent's descriptor."""

    def __init__(self, share_folder, upload_relpath):
        self._share = share_folder
        self._relpath = _components(upload_relpath)
        self._fd = -1
        try:
            fd = os.open(share_folder, os.O_RDONLY | os.O_DIRECTORY)
        except OSError:
            raise AddonError(NO_SHARE_TEXT) from None
        try:
            for name in self._relpath:
                fd = self._descend(fd, name)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd

    @staticmethod
    def _open_level(fd, name):
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)

    def _descend(self, fd, name):
        """The descriptor of the folder ``name`` below ``fd`` (made when missing); ``fd`` is closed."""
        try:
            try:
                child = self._open_level(fd, name)
            except FileNotFoundError:
                _make(name, dir_fd=fd)
                child = self._open_level(fd, name)
        except OSError as exc:
            if exc.errno in _NOT_FOLDER:
                raise AddonError(NOT_A_FOLDER_TEXT.format(name=name)) from None
            raise
        os.close(fd)
        return child

    def part_path(self, name):
        return os.path.join(self._share, *self._relpath, name)

    def create_part(self, name):
        return os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _NOFOLLOW, FILE_MODE, dir_fd=self._fd)

    def open_read(self, name):
        return os.open(name, os.O_RDONLY | _NOFOLLOW, dir_fd=self._fd)

    def unlink(self, name):
        os.unlink(name, dir_fd=self._fd)

    def publish(self, part, final):
        """Hard-link ``part`` as ``final`` (fails when it exists) and remove ``part``.

        Where the mount refuses hard links, ``rename`` instead; on POSIX that replaces an existing file, which the
        8 random hex digits of the name make a deliberate collision only.
        """
        try:
            os.link(part, final, src_dir_fd=self._fd, dst_dir_fd=self._fd, follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in _NO_LINKS:
                raise
            os.rename(part, final, src_dir_fd=self._fd, dst_dir_fd=self._fd)
            return
        try:
            os.unlink(part, dir_fd=self._fd)
        except OSError:
            pass  # the zip is published; a stray .part is only clutter

    def close(self):
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1


def use_descriptors():
    """True where ``dir_fd`` and ``O_DIRECTORY`` exist (not Windows)."""
    return os.open in os.supports_dir_fd and hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW')


def open_target(share_folder, upload_relpath, use_fd=None):
    """The target for ``<share_folder>/<upload_relpath>``; ``use_fd`` forces the flavor (tests)."""
    use_fd = use_descriptors() if use_fd is None else use_fd
    return (PosixTarget if use_fd else PathTarget)(share_folder, upload_relpath)
