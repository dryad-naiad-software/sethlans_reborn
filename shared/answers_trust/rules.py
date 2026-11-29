# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Who may change or read a secret file (FR-UA-3, owner decision 2026-11-29 b), pure checks.

One rule for the answers file and every ``*_file`` it names, on every OS:
only the user, Administrators, SYSTEM or TrustedInstaller (POSIX: root or
the effective uid) may own the file, change it or read it. The folder
holding it is checked for change only.

Windows (:class:`WinAccess`): a NULL DACL fails (anyone may do anything);
an untrusted or missing owner fails (an owner may rewrite the DACL). The
deny ACE types (``ACCESS_DENIED`` and its _OBJECT, _CALLBACK and
_CALLBACK_OBJECT forms) are ignored, which can only make the check
stricter; every other ACE type counts as granting (fail closed), and one
whose SID is not read (anything but ``ACCESS_ALLOWED`` and
``ACCESS_ALLOWED_CALLBACK``) counts as an unknown account. Inherit-only
ACEs apply to children, not to the object, and are skipped. OWNER RIGHTS
counts as the owner.

POSIX (:class:`PosixAccess`): owner root or the euid; no group or other
write bit (``0o022``), no group or other read bit (``0o044``).

The functions return user-facing sentences (for the unattended-setup log
and result JSON); they never see a file's contents.
"""
from dataclasses import dataclass
from typing import FrozenSet, Iterable, List, Optional, Tuple, Union

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
GENERIC_ALL = 0x10000000
FILE_READ_DATA = 0x1
FILE_WRITE_DATA = 0x2  # a folder: add a file
FILE_APPEND_DATA = 0x4  # a folder: add a subfolder
FILE_WRITE_EA = 0x10
FILE_DELETE_CHILD = 0x40  # a folder: delete (and so replace) any file in it
FILE_WRITE_ATTRIBUTES = 0x100
DELETE = 0x10000
WRITE_DAC = 0x40000
WRITE_OWNER = 0x80000
WRITE_BITS = (GENERIC_ALL | GENERIC_WRITE | FILE_WRITE_DATA | FILE_APPEND_DATA | FILE_WRITE_EA
              | FILE_DELETE_CHILD | FILE_WRITE_ATTRIBUTES | DELETE | WRITE_DAC | WRITE_OWNER)
READ_BITS = GENERIC_ALL | GENERIC_READ | FILE_READ_DATA
INHERIT_ONLY_ACE = 0x8
# ACCESS_DENIED, ACCESS_DENIED_OBJECT, ACCESS_DENIED_CALLBACK, ACCESS_DENIED_CALLBACK_OBJECT
DENY_ACE_TYPES = frozenset({0x1, 0x6, 0xA, 0xC})
OWNER_RIGHTS_SID = 'S-1-3-4'
POSIX_WRITE_BITS = 0o022
POSIX_READ_BITS = 0o044

_WELL_KNOWN = {
    'S-1-1-0': 'Everyone',
    'S-1-5-11': 'Authenticated Users',
    'S-1-5-32-545': 'Users',
    'S-1-5-32-546': 'Guests',
    'S-1-5-4': 'INTERACTIVE',
    'S-1-5-7': 'ANONYMOUS LOGON',
    'S-1-3-0': 'CREATOR OWNER',
}
_WIN_TRUSTED = "you, Administrators, SYSTEM or TrustedInstaller"
_POSIX_TRUSTED = "you or root"


@dataclass(frozen=True)
class WinAccess:
    """A Windows object's owner SID and ACEs ``(type, flags, mask, sid)``; ``aces`` None: NULL DACL."""
    owner: str
    aces: Optional[Tuple[Tuple[int, int, int, str], ...]]


@dataclass(frozen=True)
class PosixAccess:
    """A POSIX object's owner uid and permission bits."""
    uid: int
    mode: int


Access = Union[WinAccess, PosixAccess]


def account_name(sid: str) -> str:
    """A readable name for ``sid`` (a few well-known groups), else the SID itself."""
    if not sid:
        return "an account in an access entry of a kind this check does not read"
    return _WELL_KNOWN.get(sid, f"the account {sid}")


def _granted(access: WinAccess, bits: int, trusted: FrozenSet[str]) -> List[str]:
    """Untrusted SIDs an applying access-allowed ACE grants any of ``bits``, in ACE order.

    OWNER RIGHTS stands for the object's owner, so it is trusted exactly
    when the owner is (Python's ``mkdir(mode=0o700)`` on Windows writes it).
    """
    if access.owner in trusted:
        trusted = trusted | {OWNER_RIGHTS_SID}
    names: List[str] = []
    for ace_type, ace_flags, mask, sid in access.aces or ():
        if ace_type in DENY_ACE_TYPES or ace_flags & INHERIT_ONLY_ACE or not mask & bits:
            continue
        if sid in trusted:
            continue
        name = account_name(sid)
        if name not in names:
            names.append(name)
    return names


def _join(names: Iterable[str]) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def write_problems(access: Access, subject: str, trusted: FrozenSet) -> List[str]:
    """Why accounts other than ``trusted`` could change ``subject`` (empty: none can).

    ``subject`` names the object in the sentences (e.g. ``"The answers
    file C:\\x\\answers.ini"``); ``trusted`` holds SIDs (Windows) or uids
    (POSIX).
    """
    if isinstance(access, PosixAccess):
        problems = []
        if access.uid not in trusted:
            problems.append(f"{subject} is owned by another account (uid {access.uid}); "
                            f"it must belong to {_POSIX_TRUSTED}.")
        if access.mode & POSIX_WRITE_BITS:
            problems.append(f"{subject} can be changed by other accounts (mode {access.mode & 0o7777:04o}); "
                            f"remove the group and other write permission.")
        return problems
    if access.aces is None:
        return [f"{subject} has no access list, so anyone can change it; "
                f"only {_WIN_TRUSTED} may change it."]
    problems = []
    if not access.owner:
        problems.append(f"{subject} has no owner; it must belong to {_WIN_TRUSTED}.")
    elif access.owner not in trusted:
        problems.append(f"{subject} is owned by {account_name(access.owner)}; it must belong to {_WIN_TRUSTED}.")
    names = _granted(access, WRITE_BITS, trusted)
    if names:
        problems.append(f"{subject} can be changed by {_join(names)}; only {_WIN_TRUSTED} may change it.")
    return problems


def read_problems(access: Access, subject: str, trusted: FrozenSet) -> List[str]:
    """Why accounts other than ``trusted`` could read ``subject`` (empty: none can).

    The owner is not repeated here (:func:`write_problems` reports it).
    """
    if isinstance(access, PosixAccess):
        if access.mode & POSIX_READ_BITS:
            return [f"{subject} can be read by other accounts (mode {access.mode & 0o7777:04o}); "
                    f"remove the group and other read permission."]
        return []
    if access.aces is None:
        return [f"{subject} has no access list, so anyone can read it; only {_WIN_TRUSTED} may read it."]
    names = _granted(access, READ_BITS, trusted)
    if names:
        return [f"{subject} can be read by {_join(names)}; only {_WIN_TRUSTED} may read it."]
    return []
