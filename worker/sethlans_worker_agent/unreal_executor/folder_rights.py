# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Is a folder on a POSIX system safe to run Unreal from? (#749, UL-ENG-3)

Whoever may write to a folder on the way to the engine or the cache can
rename what is below it and put his own there; unlike on Windows an open
file does not stop that. So ``check_way`` goes down a path one component at
a time and, for each:

1. looks up its file system in the mount table, before the path itself is
   touched (a dead network mount would never answer);
2. requires root or the worker as its owner, a link included;
3. for a folder, refuses write rights of others, and of a group, unless the
   folder is sticky (nobody can rename the files of another there). A group
   is fine when it is the worker's own group and holds exactly the worker,
   which is how many systems set up a home folder. A member list without the
   worker is not taken for that: a company directory may not tell. Nor is a
   path with an access list, whose rights for others show as the group's.

A link is followed one step at a time under the same rules, or refused when
the caller wants none. ``strict_from`` names a folder from which on the
sticky bit excuses nothing: anyone could still add files there.

``check_files`` judges the files directly in one folder.
"""
import functools
import stat
from typing import List, Optional, Tuple

from sethlans_worker_agent import mount_table
from sethlans_worker_agent.unreal_executor import posix_facts

MAX_LINKS = 40  # the kernel's own limit
MAX_FILES = 50000  # in one folder; many times what an engine has beside its programs
ROOT_UID = 0


class RightsError(Exception):
    """The path must not be used; the text says why, for people."""


class LinkError(RightsError):
    """A link where none is allowed."""


class _Way:
    def __init__(self, facts: posix_facts.PosixFacts, strict_from: Optional[str] = None):
        self.facts = facts
        self.uid = facts.euid()
        self.strict_from = None if strict_from is None else strict_from.rstrip('/') + '/'
        self.mounts = mount_table.parse(facts.mountinfo())
        self.links = 0

    def check_type(self, path: str, allowed) -> None:
        kind = mount_table.fs_type(self.mounts, path)
        if kind not in allowed:
            raise RightsError(f"a file system of type {kind} holds {path}; use a local disk of this computer")

    def check_owner(self, path: str, st) -> None:
        if st.st_uid not in (ROOT_UID, self.uid):
            raise RightsError(f"another account owns {path}; it must belong to root or to the worker's account")

    def check_folder(self, path: str, st) -> None:
        self.check_owner(path, st)
        strict = self.strict_from is not None and f'{path}/'.startswith(self.strict_from)
        if strict or not st.st_mode & stat.S_ISVTX:
            self.check_writers(path, st, 'chmod o-w', 'chmod g-w')

    def check_writers(self, path: str, st, no_others: str, no_group: str) -> None:
        """Only the owner may write to ``path``; the last two are the commands that make it so."""
        if st.st_mode & stat.S_IWOTH:
            raise RightsError(f"every account may write to {path}; remove that right ({no_others})")
        if st.st_mode & stat.S_IWGRP and not self._only_the_worker(path, st.st_gid):
            raise RightsError(f"a group may write to {path}; remove that right ({no_group})")

    @functools.cached_property
    def _private_group(self) -> Optional[int]:
        """The worker's own group when the worker is its one member. Looked up once, when first needed."""
        group = self.facts.primary_group(self.uid)
        return group if group is not None and self.facts.group_members(group) == {self.uid} else None

    def _only_the_worker(self, path: str, gid: int) -> bool:
        return gid == self._private_group and not self.facts.has_access_list(path)


def _split(path: str) -> List[str]:
    return [part for part in path.split('/') if part and part != '.']


def check_way(path: str, facts: Optional[posix_facts.PosixFacts] = None, follow_links: bool = True,
              judge_last: bool = True, strict_from: Optional[str] = None) -> Tuple[str, bool]:
    """Check ``/`` and every component of the absolute ``path``. Returns ``(path without links, it exists)``.

    ``judge_last=False``: owner and write rights of the last folder are the caller's to check.
    ``strict_from``: a folder on the way; it and all below it must not be open to others, sticky or not.
    Stops at the first component that does not exist. Raises ``RightsError`` or ``OSError``.
    """
    way = _Way(facts or posix_facts.current, strict_from)
    way.check_type('/', mount_table.PASSABLE_TYPES)
    way.check_folder('/', way.facts.lstat('/'))
    done, waiting = '', _split(path)
    while waiting:
        part = waiting.pop(0)
        if part == '..':  # only out of a link; the folder above was checked on the way down
            done = done.rpartition('/')[0]
            continue
        here = f'{done}/{part}'
        way.check_type(here, mount_table.PASSABLE_TYPES)
        try:
            st = way.facts.lstat(here)
        except FileNotFoundError:
            way.check_type(here, mount_table.LOCAL_TYPES)  # where it would be made
            return '/'.join([here, *waiting]), False
        if not stat.S_ISLNK(st.st_mode):
            if waiting or judge_last:
                _check_component(way, here, st, bool(waiting))
            done = here
            continue
        if not follow_links:
            raise LinkError(f"{here} is a link")
        way.check_owner(here, st)
        done, waiting = _follow(way, here, done, waiting)
    done = done or '/'
    way.check_type(done, mount_table.LOCAL_TYPES)
    return done, True


def check_files(folder: str, facts: Optional[posix_facts.PosixFacts] = None) -> None:
    """Every regular file directly in ``folder`` belongs to root or the worker, and nobody else may write to it.

    Folders below and links are not followed. Raises ``RightsError`` or ``OSError``.
    """
    way = _Way(facts or posix_facts.current)
    names = way.facts.names(folder, MAX_FILES + 1)
    if len(names) > MAX_FILES:
        raise RightsError(f"{folder} holds more than {MAX_FILES} files, too many to check")
    for name in names:
        path = f'{folder}/{name}'
        st = way.facts.lstat(path)
        if stat.S_ISREG(st.st_mode):
            way.check_owner(path, st)
            way.check_writers(path, st, f'chmod o-w "{folder}"/*', f'chmod g-w "{folder}"/*')


def _check_component(way: _Way, path: str, st, more: bool) -> None:
    if stat.S_ISDIR(st.st_mode):
        way.check_folder(path, st)
    elif more:
        raise RightsError(f"{path} is not a folder")


def _follow(way: _Way, link: str, folder: str, waiting: List[str]) -> Tuple[str, List[str]]:
    way.links += 1
    if way.links > MAX_LINKS:
        raise RightsError(f"{link} leads to too many links")
    target = way.facts.readlink(link)
    return ('' if target.startswith('/') else folder), _split(target) + waiting
