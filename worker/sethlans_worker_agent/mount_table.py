# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The kernel's mount table: which file system a path is on, and what is mounted where (#749, #750).

Reads the text of ``/proc/self/mountinfo`` only, never a path in it: a ``stat``
on a network mount whose server is gone does not come back.

A line is ``id parent dev root mount-point options [fields] - type source ...``
(``proc_pid_mountinfo(5)``). The walk follows the parent ids as the kernel
does, so a mount hidden by a later one on a folder above it is not taken for
the visible one, and of several on one folder the last on top counts.

``parse`` gives every mount, also the hidden ones; ``is_visible`` tells them
apart. ``device``, ``root`` and ``source`` say what is mounted. A line where
one of them cannot be read is kept all the same: it may hide another mount.
"""
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

TABLE = '/proc/self/mountinfo'
# File systems whose files are on a disk of this computer.
LOCAL_TYPES = frozenset({'ext2', 'ext3', 'ext4', 'xfs', 'btrfs', 'f2fs', 'zfs', 'bcachefs', 'jfs', 'reiserfs',
                         'nilfs2'})
# Fine for a folder on the way, not for the engine or the cache: memory and image file systems of this computer.
PASSABLE_TYPES = LOCAL_TYPES | {'overlay', 'tmpfs', 'ramfs', 'rootfs', 'squashfs', 'erofs', 'devtmpfs'}
_OCTAL = re.compile(r'\\([0-7]{3})')
_DEVICE = re.compile(r'([0-9]+):([0-9]+)')


@dataclass(frozen=True)
class Mount:
    ident: str
    parent: str
    point: str
    fs_type: str
    device: Optional[Tuple[int, int]]  # (major, minor); None when the line does not say
    root: str                          # the folder of that file system that is mounted here
    source: str                        # as its file system names it; '' when the line does not say


def read() -> str:
    """The table's text; ``OSError`` on a system without one. Undecodable bytes in a name are kept."""
    # Only '\n' ends a line here: the kernel writes a carriage return in a folder's name as it is.
    with open(TABLE, encoding='utf-8', errors='surrogateescape', newline='\n') as handle:
        return handle.read()


def parse(text: str) -> Tuple[Mount, ...]:
    """The mounts in the table's order; a line that is not one is left out."""
    found = []
    for line in text.split('\n'):
        head, separator, tail = line.partition(' - ')
        fields, after = head.split(' '), tail.split(' ')
        if not separator or len(fields) < 6 or not after[0]:
            continue
        found.append(Mount(fields[0], fields[1], _unescape(fields[4]), after[0], _device(fields[2]),
                           _unescape(fields[3]), _unescape(after[1]) if len(after) > 1 else ''))
    return tuple(found)


def _device(text: str) -> Optional[Tuple[int, int]]:
    match = _DEVICE.fullmatch(text)
    return (int(match.group(1)), int(match.group(2))) if match else None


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


def is_visible(mounts: Tuple[Mount, ...], mount: Mount) -> bool:
    """Whether its folder shows this mount, not one mounted later there or on a folder above."""
    return find(mounts, mount.point) is mount


def prefixes(path: str) -> List[str]:
    """``/a/b`` gives ``['/a', '/a/b']``."""
    parts = [part for part in path.split('/') if part]
    return ['/' + '/'.join(parts[:depth]) for depth in range(1, len(parts) + 1)]


def fs_type(mounts: Tuple[Mount, ...], path: str) -> str:
    """The file system type of ``path``, or ``'unknown'``."""
    mount = find(mounts, path)
    return mount.fs_type if mount is not None else 'unknown'
