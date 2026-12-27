# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a POSIX system says about files, accounts and mounts (#749).

The rules about folder rights and mounts (``mount_table``, ``folder_rights``,
``posix_engine``, ``posix_cache``) ask only a ``PosixFacts`` object, so tests
on any system can give them another answer. ``current`` is the object in use.

``pwd``, ``grp`` and ``os.getxattr`` do not exist on Windows; they are named
only inside the methods, which run on a POSIX system.
"""
import errno
import itertools
import os
from typing import FrozenSet, List, Optional

MOUNTINFO = '/proc/self/mountinfo'
CAPABILITY_ATTRIBUTE = 'security.capability'
ACCESS_LIST_ATTRIBUTE = 'system.posix_acl_access'
_NO_ATTRIBUTE = frozenset({errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP})


def _has_attribute(path: str, name: str) -> bool:
    """Whether the file itself carries the attribute. One that cannot be read raises ``OSError``."""
    read = getattr(os, 'getxattr', None)
    if read is None:  # macOS: both attributes asked for here are Linux features
        return False
    try:
        return bool(read(path, name, follow_symlinks=False))
    except OSError as exc:
        if exc.errno in _NO_ATTRIBUTE:
            return False
        raise


class PosixFacts:
    """The real answers. Every method may raise ``OSError``."""

    def euid(self) -> Optional[int]:
        """The effective user id; ``None`` on a system without one."""
        get = getattr(os, 'geteuid', None)
        return None if get is None else get()

    def lstat(self, path: str) -> os.stat_result:
        return os.lstat(path)

    def readlink(self, path: str) -> str:
        return os.readlink(path)

    def may_execute(self, path: str) -> bool:
        return os.access(path, os.X_OK, effective_ids=os.access in os.supports_effective_ids)

    def has_capability(self, path: str) -> bool:
        """Whether the program file carries Linux capabilities."""
        return _has_attribute(path, CAPABILITY_ATTRIBUTE)

    def has_access_list(self, path: str) -> bool:
        """Whether the path has an access list (``setfacl``) beside its mode bits."""
        return _has_attribute(path, ACCESS_LIST_ATTRIBUTE)

    def names(self, folder: str, most: int) -> List[str]:
        """The names in the folder, ``most`` of them at the most."""
        with os.scandir(folder) as entries:
            return [entry.name for entry in itertools.islice(entries, most)]

    def primary_group(self, uid: int) -> Optional[int]:
        """The account's own group in the user database, or ``None`` for an unknown account."""
        import pwd
        try:
            return pwd.getpwuid(uid).pw_gid
        except KeyError:
            return None

    def group_members(self, gid: int) -> FrozenSet[int]:
        """The user ids of the group: listed members, and accounts whose own group it is.

        A listed name without an account counts as ``-1``, so it is never taken for the worker.
        """
        import grp
        import pwd
        accounts = pwd.getpwall()
        ids = {account.pw_name: account.pw_uid for account in accounts}
        members = {account.pw_uid for account in accounts if account.pw_gid == gid}
        try:
            members.update(ids.get(name, -1) for name in grp.getgrgid(gid).gr_mem)
        except KeyError:
            pass  # a group without an entry has no listed members
        return frozenset(members)

    def mountinfo(self) -> str:
        # Only '\n' ends a line here: the kernel writes a carriage return in a folder's name as it is.
        with open(MOUNTINFO, encoding='utf-8', errors='surrogateescape', newline='\n') as handle:
            return handle.read()

    def mkdir(self, path: str, mode: int) -> None:
        os.mkdir(path, mode)

    def open(self, path, **kwargs):
        return open(path, **kwargs)


current = PosixFacts()  # patch surface for tests
