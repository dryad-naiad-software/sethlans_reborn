# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which file system a path is on, from the kernel's mount table (#749).

Reads the text of ``/proc/self/mountinfo`` only, never the path: a ``stat``
on a network mount whose server is gone does not come back.

A line is ``id parent dev root mount-point options [fields] - type source ...``
(``proc_pid_mountinfo(5)``). The walk follows the parent ids as the kernel
does, so a mount hidden by a later one on a folder above it is not taken for
the visible one, and of several on one folder the last on top counts.
"""
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

# File systems whose files are on a disk of this computer.
LOCAL_TYPES = frozenset({'ext2', 'ext3', 'ext4', 'xfs', 'btrfs', 'f2fs', 'zfs', 'bcachefs', 'jfs', 'reiserfs',
                         'nilfs2'})
# Fine for a folder on the way, not for the engine or the cache: memory and image file systems of this computer.
PASSABLE_TYPES = LOCAL_TYPES | {'overlay', 'tmpfs', 'ramfs', 'rootfs', 'squashfs', 'erofs', 'devtmpfs'}
_OCTAL = re.compile(r'\\([0-7]{3})')


@dataclass(frozen=True)
class Mount:
    ident: str
    parent: str
    point: str
    fs_type: str


def parse(text: str) -> Tuple[Mount, ...]:
    """The mounts in the table's order; a line that is not one is left out."""
    found = []
    for line in text.split('\n'):
        head, separator, tail = line.partition(' - ')
        fields, after = head.split(' '), tail.split(' ')
        if not separator or len(fields) < 6 or not after[0]:
            continue
        found.append(Mount(fields[0], fields[1], _unescape(fields[4]), after[0]))
    return tuple(found)


def _unescape(text: str) -> str:
    """The kernel writes a space, tab, line break and backslash as ``\\040`` and so on."""
    return _OCTAL.sub(lambda match: chr(int(match.group(1), 8)), text)


def _on_top(mounts_at: Dict[Tuple[str, str], Mount], mount: Mount, point: str) -> Mount:
    seen = {mount.ident}
    while (above := mounts_at.get((mount.ident, point))) is not None and above.ident not in seen:
        seen.add(above.ident)
        mount = above
    return mount


def _root(mounts: Tuple[Mount, ...]) -> Optional[Mount]:
    known = {mount.ident for mount in mounts}
    roots = [m for m in mounts if m.point == '/' and (m.parent not in known or m.parent == m.ident)]
    return roots[-1] if roots else None


def find(mounts: Tuple[Mount, ...], path: str) -> Optional[Mount]:
    """The mount that holds the absolute, link-free ``path``; ``None`` when the table does not say."""
    mount = _root(mounts)
    if mount is None:
        return None
    mounts_at = {(m.parent, m.point): m for m in mounts if m.parent != m.ident}
    mount = _on_top(mounts_at, mount, '/')
    for prefix in prefixes(path):
        mount = _on_top(mounts_at, mount, prefix)
    return mount


def prefixes(path: str) -> List[str]:
    """``/a/b`` gives ``['/a', '/a/b']``."""
    parts = [part for part in path.split('/') if part]
    return ['/' + '/'.join(parts[:depth]) for depth in range(1, len(parts) + 1)]


def fs_type(mounts: Tuple[Mount, ...], path: str) -> str:
    """The file system type of ``path``, or ``'unknown'``."""
    mount = find(mounts, path)
    return mount.fs_type if mount is not None else 'unknown'
