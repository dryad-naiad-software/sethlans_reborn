# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reading the share through its local folder, on a system without UNC paths
(UL-SH-3, UL-SH-5).

Every function here **touches the share** and may block on a dead mount:
call them only in a probe pool thread or a stream worker, never on the job
thread (UL-SH-6).

* ``open_root(root)``: the folder of ``share_folder.locate``, resolved once
  and opened. For a mount, the opened folder's device number must equal the
  mount entry's; for a configured folder, the resolved folder must pass the
  cache-folder rules again (a link could hide the cache).
* ``find(real_root, names)``: the real path of ``names`` below the root. Each
  name is taken exactly, else by a single match ignoring case in a listing of
  at most ``MAX_ENTRIES`` entries; two such matches are refused. A link is
  followed only while it stays inside the root.
* ``open_file(root_fd, parts)``: opens a found file for reading, going down
  from the opened root one folder at a time and following no link, so a
  folder or file swapped for a link after ``find`` is refused, never read. The
  opened file must be a regular file; the check is on the descriptor itself.

``ShareNameError`` is a refusal of the name; a plain ``OSError`` is the
share's. Texts name files relative to the share only.
"""
import errno
import os
import stat
from contextlib import contextmanager
from typing import Iterator, Sequence, Tuple

from sethlans_worker_agent import config_unreal, share_folder
from sethlans_worker_agent.share_folder import ShareFolderError
from shared.unreal.unc import UncPath, fold_component

MAX_ENTRIES = 10_000  # the most entries of a folder that are compared to find a name without case

# O_PATH (Linux): a folder that may be passed but not listed can still be gone through.
_DIR_FLAGS = (getattr(os, 'O_PATH', os.O_RDONLY) | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
              | getattr(os, 'O_CLOEXEC', 0))
# O_NONBLOCK: opening a pipe that somebody put there returns at once, and the regular-file check refuses it.
_FILE_FLAGS = (os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
               | getattr(os, 'O_NOCTTY', 0) | getattr(os, 'O_CLOEXEC', 0))

OTHER_FILE_SYSTEM = "The mounted folder of {share} is covered by another file system; mount it again, or set share_folder."
EMPTY = "The folder set in share_folder is empty. Mount {share} there, or set share_folder to the folder that holds its files."


class ShareNameError(Exception):
    """A name on the share is refused; the text follows "The ... path on the share"."""


@contextmanager
def open_root(root: UncPath) -> Iterator[Tuple[int, str]]:
    """``(descriptor, real path)`` of the share root; ``ShareFolderError``, or ``OSError`` from the share."""
    located = share_folder.locate(root)
    real = os.path.realpath(located.folder, strict=True)
    if located.configured:
        share_folder.refuse_folder(real, os.path.realpath(config_unreal.CACHE_DIR))
    fd = os.open(real, _DIR_FLAGS)
    try:
        if not located.configured:
            device = os.fstat(fd).st_dev
            if (os.major(device), os.minor(device)) != located.device:
                raise ShareFolderError(OTHER_FILE_SYSTEM.format(share=root.canonical))
        yield fd, real
    finally:
        os.close(fd)


def check_root(root: UncPath) -> None:
    """The probe of the root (UL-SH-4): it opens as a folder; a configured one is not empty."""
    with open_root(root) as (_fd, real):
        if not config_unreal.SHARE_FOLDER:
            return
        with os.scandir(real) as entries:
            if next(entries, None) is None:
                raise ShareFolderError(EMPTY.format(share=root.canonical))


def _match(folder: str, name: str) -> str:
    """``name`` as ``folder`` spells it: exactly, else the single match ignoring case."""
    try:
        os.lstat(os.path.join(folder, name))
        return name
    except FileNotFoundError:
        wanted = fold_component(name)
    found = []
    with os.scandir(folder) as entries:
        for count, entry in enumerate(entries, 1):
            if count > MAX_ENTRIES:
                raise ShareNameError(f"does not exist as written, and its folder has more than {MAX_ENTRIES} entries "
                                     "to look through for another spelling.")
            if fold_component(entry.name) == wanted:
                found.append(entry.name)
    if len(found) > 1:
        raise ShareNameError(f"does not exist as written, and {len(found)} names differ from it only by case.")
    if not found:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT))
    return found[0]


def find(real_root: str, names: Sequence[str], *, last_link: bool = True) -> str:
    """The real path of ``names`` below ``real_root``. With ``last_link`` false the last name must not be a link."""
    current = real_root
    for index, name in enumerate(names):
        path = os.path.join(current, _match(current, name))
        if not last_link and index == len(names) - 1 and stat.S_ISLNK(os.lstat(path).st_mode):
            raise ShareNameError("is a symlink or junction.")
        current = os.path.realpath(path, strict=True)
        if os.path.commonpath((current, real_root)) != real_root:
            raise ShareNameError("leads outside the share.")
    return current


def parts_below(real_root: str, path: str) -> Tuple[str, ...]:
    """The names from ``real_root`` down to the found ``path``."""
    return tuple(part for part in os.path.relpath(path, real_root).split(os.sep) if part != os.curdir)


def _step(name: str, flags: int, folder_fd: int) -> int:
    try:
        return os.open(name, flags, dir_fd=folder_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):  # O_NOFOLLOW met a link, also in place of a folder
            raise ShareNameError("was replaced while it was opened.") from exc
        raise


def open_folder(root_fd: int, parts: Sequence[str]) -> int:
    """A descriptor of the folder ``parts`` below the opened root, no link followed. The caller closes it."""
    fd = os.dup(root_fd)
    try:
        for name in parts:
            below = _step(name, _DIR_FLAGS, fd)
            os.close(fd)
            fd = below
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_file(root_fd: int, parts: Sequence[str]):
    """The regular file ``parts`` below the opened root as a binary reader."""
    if not parts:
        raise ShareNameError("is not a regular file.")
    folder_fd = open_folder(root_fd, parts[:-1])
    try:
        fd = _step(parts[-1], _FILE_FLAGS, folder_fd)
    finally:
        os.close(folder_fd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ShareNameError("is not a regular file.")
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise
