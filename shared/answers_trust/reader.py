# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Read a secret file once, checking the very file read (FR-UA-3).

:func:`read_checked` opens the file one time and checks that open file
(POSIX ``fstat``; Windows ``GetSecurityInfo`` on its handle), so a file
swapped in at the path after the check is never what is read; this
follows ``shared.settings_file_io.read_owned_file``. A link or junction at
the path is refused, never followed (POSIX ``O_NOFOLLOW``; Windows
``FILE_FLAG_OPEN_REPARSE_POINT`` and the opened file's attributes); the
open does not block on a FIFO. The folder holding the file (links in its
path resolved) is checked for change by others. The rules themselves are
in ``shared.answers_trust.rules``.

Every problem is a user-facing sentence; the file's bytes are returned
only when there is none, and never appear in a problem.
"""
import errno
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import FrozenSet, List, Optional, Tuple

from shared import owner_only_acl
from shared import owner_only_acl_win_access as _acl_access
from shared.answers_trust import rules
from shared.data_folder_rules import is_link
from shared.settings_file_io import read_capped

DEFAULT_LIMIT = 64 * 1024
_POSIX_FLAGS = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                | getattr(os, "O_CLOEXEC", 0))


@dataclass(frozen=True)
class CheckedFile:
    """The bytes of a file that passed every check, or ``None`` and the problems."""
    data: Optional[bytes]
    problems: Tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


def _is_windows() -> bool:
    return sys.platform == "win32"


def trusted_accounts() -> FrozenSet:
    """Who may own, change and read a secret file: SIDs on Windows, uids on POSIX.

    Windows: this process's user (and the token's default owner, which is
    Administrators when elevated), SYSTEM, Administrators and
    TrustedInstaller. POSIX: root and the effective uid.
    """
    if _is_windows():
        return owner_only_acl.current_owner_sids() | owner_only_acl.SYSTEM_OWNER_SIDS
    return frozenset({0, os.geteuid()})


def _to_win_access(owner: str, aces) -> rules.WinAccess:
    return rules.WinAccess(owner, None if aces is None else tuple(aces))


def _access_of_fd(fd: int) -> rules.Access:
    if _is_windows():
        return _to_win_access(*_acl_access.read_access_fd(fd))
    info = os.fstat(fd)
    return rules.PosixAccess(info.st_uid, stat.S_IMODE(info.st_mode))


def folder_access(folder: Path) -> rules.Access:
    """Who owns and may use ``folder`` (Windows: read by name; POSIX: ``stat``)."""
    if _is_windows():
        return _to_win_access(*_acl_access.read_access(str(folder)))
    info = os.stat(folder)
    return rules.PosixAccess(info.st_uid, stat.S_IMODE(info.st_mode))


def _open(path: Path) -> int:
    if _is_windows():
        return _acl_access.open_read_no_follow(str(path))
    return os.open(path, _POSIX_FLAGS)


def error_reason(exc: OSError) -> str:
    """A short reason for ``exc`` fit for a user-facing sentence."""
    if isinstance(exc, PermissionError):
        return "permission denied"
    return exc.strerror or type(exc).__name__


def _link_problem(subject: str) -> str:
    return f"{subject} is a link or junction; give the path of the file itself."


def _path_problem(path: Path, subject: str) -> Optional[str]:
    """What the path itself (not followed) is wrong for, or ``None`` for a plain file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return f"{subject} does not exist."
    except OSError as exc:
        return f"{subject} could not be opened ({error_reason(exc)})."
    if is_link(path):
        return _link_problem(subject)
    if stat.S_ISDIR(info.st_mode):
        return f"{subject} is a folder, not a file."
    if not stat.S_ISREG(info.st_mode):
        return f"{subject} is not a regular file."
    return None


def _folder_problems(path: Path, what: str, trusted: FrozenSet) -> List[str]:
    folder = Path(os.path.realpath(path.parent))
    subject = f"The folder {folder} holding the {what}"
    try:
        access = folder_access(folder)
    except OSError as exc:
        return [f"{subject} could not be checked ({error_reason(exc)})."]
    return rules.write_problems(access, subject, trusted)


def _file_problems(fd: int, subject: str, trusted: FrozenSet) -> List[str]:
    try:
        info = os.fstat(fd)
        if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return [_link_problem(subject)]
        if not stat.S_ISREG(info.st_mode):
            return [f"{subject} is not a regular file."]
        access = _access_of_fd(fd)
    except OSError as exc:
        return [f"{subject} could not be checked ({error_reason(exc)})."]
    return rules.write_problems(access, subject, trusted) + rules.read_problems(access, subject, trusted)


def _open_and_check(path: Path, subject: str, trusted: FrozenSet, limit: int) -> Tuple[Optional[bytes], List[str]]:
    """Open once, check the open file, and with no problem read it capped."""
    try:
        fd = _open(path)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):  # O_NOFOLLOW (EMLINK: FreeBSD) after a swap
            return None, [_link_problem(subject)]
        return None, [f"{subject} could not be opened ({error_reason(exc)})."]
    try:
        problems = _file_problems(fd, subject, trusted)
        if problems:
            return None, problems
        return read_capped(fd, limit), []
    except OSError as exc:
        return None, [f"{subject} could not be read ({error_reason(exc)})."]
    finally:
        os.close(fd)


def read_checked(path, *, what: str = "answers file", limit: int = DEFAULT_LIMIT) -> CheckedFile:
    """Read ``path`` when only trusted accounts can own, change or read it.

    ``what`` names the file in the problems (``"answers file"``,
    ``"password file"``). The path is made absolute. Returns the bytes
    (at most ``limit``) and no problems, or ``data=None`` and every
    problem found: the path (missing, a link, not a regular file), the
    folder (changeable by others), the open file (owner, change, read),
    the size. Never raises for a problem with the file.
    """
    path = Path(os.path.abspath(os.fspath(path)))
    subject = f"The {what} {path}"
    try:
        trusted = trusted_accounts()
    except OSError as exc:
        return CheckedFile(None, (f"The {what} could not be checked: this account's identity "
                                  f"could not be read ({error_reason(exc)}).",))
    problem = _path_problem(path, subject)
    if problem:
        return CheckedFile(None, (problem,))
    problems = _folder_problems(path, what, trusted)
    if problems:  # the file is not even opened
        return CheckedFile(None, tuple(problems))
    data, problems = _open_and_check(path, subject, trusted, limit)
    if not problems and len(data) > limit:
        problems.append(f"{subject} is larger than {limit} bytes.")
    if problems:
        return CheckedFile(None, tuple(problems))
    return CheckedFile(data, ())
