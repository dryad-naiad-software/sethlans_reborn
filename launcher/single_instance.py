# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Single-instance lock for the launcher (FR-14b).

One launcher per settings folder. The lock is an OS lock on
``<settings folder>/.launcher.lock``, held for the launcher's life and
let go by the OS when the process ends, however it ends:

* Windows: ``msvcrt.locking`` (a byte-range lock) on that file;
* POSIX: ``fcntl.flock`` on it.

The file lives in the owner-only settings folder, so another account
cannot create or hold it, and every spelling of the folder (an 8.3
short name, a junction, a symlink, a ``subst`` drive) reaches the same
file and so the same lock. The folder is named by ``os.path.realpath``.
``--reset-setup`` uses the lock to tell whether Sethlans runs.

The folder may still be one other accounts can write (one made by hand),
so the file is checked at every use: it is created owner-only when
missing, and a link, anything but a regular file, a file with hard links,
or a file another account owns is refused with :class:`LockFileError`, never locked,
changed or replaced. This account's own file that others may open (they
could then hold the lock) is made owner-only; where that fails, it is
refused too.

No Django / third-party deps — stdlib and ``shared`` only.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from shared import owner_only_acl
from shared.data_folder_rules import is_link
from shared.launcher_names import LAUNCHER_LOCK_NAME as LOCKFILE_NAME
from shared.settings_file_io import make_owner_only

_IS_WINDOWS = os.name == "nt"
_REMEDY = "Delete it (an administrator may be needed) and try again"


class LockFileError(OSError):
    """The lock file cannot be trusted or opened; the message is for the user."""

    def __init__(self, path: Path, why: str, remedy: str = _REMEDY):
        super().__init__(f"The lock file {path} {why}, so it was not used. {remedy}")


@dataclass
class LockHandle:
    """Keeps the lock: the open lock file. Keep it for the launcher's life."""

    fd: int
    path: Path


def lock_path(settings_dir: Path) -> Path:
    """``<realpath of settings_dir>/.launcher.lock``."""
    return Path(os.path.realpath(settings_dir)) / LOCKFILE_NAME


def _open_descriptor(path: Path) -> int:
    """Open or create the lock file without following a link."""
    if _IS_WINDOWS:
        # No O_NOFOLLOW: look first (so a link's target is never created), compare after.
        if is_link(path):
            raise LockFileError(path, "is a link")
        return owner_only_acl.create_owner_only_file(path, shared=True)
    return os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)


def _distrust(fd: int, path: Path) -> Optional[str]:
    """Why the opened file may not be the lock, or ``None``."""
    opened = os.fstat(fd)
    if not stat.S_ISREG(opened.st_mode):
        return "is not a regular file"
    if opened.st_nlink != 1:  # tightening it would change another file's permissions
        return "has other names (hard links)"
    if not _IS_WINDOWS:
        return None if opened.st_uid == os.geteuid() else "belongs to another account"
    if not os.path.samestat(opened, os.lstat(path)):
        return "is a link"
    return None if owner_only_acl.is_owned_by_current_user(path) else "belongs to another account"


def _refusal(path: Path, why: str) -> LockFileError:
    """The error for ``why``; a drive without file owners gets its own remedy."""
    if owner_only_acl.is_owned_by_everyone(path):
        return LockFileError(path, owner_only_acl.NO_OWNERS_WHY, owner_only_acl.NO_OWNERS_REMEDY)
    return LockFileError(path, why)


def _make_private(fd: int, path: Path) -> None:
    """Take away other accounts' access to this account's own lock file."""
    try:
        if _IS_WINDOWS:
            if not owner_only_acl.verify_owner_only(path):
                make_owner_only(path)
        elif stat.S_IMODE(os.fstat(fd).st_mode) & 0o077:
            os.fchmod(fd, 0o600)
    except OSError as exc:
        raise LockFileError(path, f"could not be made private to this account ({exc})") from exc


def _open_lock_file(path: Path) -> int:
    """The descriptor of this account's own lock file; :class:`LockFileError` otherwise."""
    try:
        fd = _open_descriptor(path)
        try:
            why = _distrust(fd, path)
            if why:
                raise _refusal(path, why)
            _make_private(fd, path)
        except BaseException:
            os.close(fd)
            raise
    except LockFileError:
        raise
    except OSError as exc:
        raise LockFileError(path, f"could not be opened ({exc})") from exc
    return fd


def _try_lock(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def acquire_single_instance_lock(settings_dir: Path) -> Optional[LockHandle]:
    """Take the lock of ``settings_dir``; ``None`` when another launcher holds it.

    The folder is created when missing (the launcher makes it owner-only
    before it gets here). Raises :class:`LockFileError` for a lock file that
    is a link, another account's or cannot be opened.
    """
    path = lock_path(settings_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = _open_lock_file(path)
    if _try_lock(fd):
        return LockHandle(fd=fd, path=path)
    os.close(fd)
    return None


def release_lock(lock: Optional[LockHandle]) -> None:
    """Let the lock go (closing the file is enough on both systems); best effort."""
    if lock is None:
        return
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(lock.fd, 0, os.SEEK_SET)
            msvcrt.locking(lock.fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    try:
        os.close(lock.fd)
    except OSError:
        pass
