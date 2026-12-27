# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Where the Sethlans share is on this computer: the only place where a UNC
path becomes a file path (UL-SH-1, UL-SH-2).

``folder_of(path, root)`` works on text and the mount table only; it never
touches the share, so any thread may call it.

* **Windows:** the UNC text, unchanged.
* **Other systems**, for the share root ``root``:

  1. ``[unreal] share_folder`` (``SETHLANS_UNREAL_SHARE_FOLDER``): an
     absolute folder that stands for the root. ``/``, a folder inside the
     Unreal cache and a folder that holds the cache are refused.
  2. Else the mount that carries the share, from ``/proc/self/mountinfo``:
     exactly type ``cifs`` or ``smb3`` (the source of a ``fuse.*`` mount is
     text any user can choose). Of several entries on one mount point the
     last one is on top. The longest match wins; a mount of a folder below
     the root is no match. ``Located.device`` is the entry's device number,
     compared with the opened folder by ``share_posix.open_root``.
  3. Else ``ShareFolderError`` with a reason naming both ways to fix it.

What a mount holds is ``//host/share/part`` from its source, or the share
plus the entry's root field. The kernel shows the part in **both** when the
part itself is the mounted root (``//host/share/part`` with root ``/part``),
and one file system mounted at two parts keeps the source of the first; so
the root field counts from the share as soon as one entry of the same device
repeats the part of the source there, and from the source's part otherwise.

A local folder never leaves this computer: no text raised here names one,
because the text of a failed job goes to the manager. The folder in use is
named only by ``description()``, for the worker's log.
"""
import posixpath
import re
import sys
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.project_archive.errors import ShareUnavailableError
from shared.unreal.unc import UncPath, fold_component

MOUNT_TABLE = '/proc/self/mountinfo'
SHARE_TYPES = frozenset({'cifs', 'smb3'})
_SYSTEM_POINTS = ('/proc', '/sys', '/dev')  # systemd keeps an autofs entry there on every machine
_ESCAPE = re.compile(r'\\([0-7]{3})')

NOT_MOUNTED = "Mount {share} on this computer, or set share_folder."
ON_DEMAND = ("{share} is not mounted now, and this computer mounts folders on demand; set share_folder, or mount "
             "{share} permanently.")
NO_TABLE = "The mounts of this computer cannot be read; set share_folder to the folder where {share} is mounted."
NOT_ABSOLUTE = "share_folder must be an absolute folder without '..'."
IS_ROOT = "share_folder must not be '/'."
IN_CACHE = "share_folder must not be inside the Unreal cache folder."
HOLDS_CACHE = "share_folder must not hold the Unreal cache folder."


class ShareFolderError(ShareUnavailableError):
    """No folder of this computer stands for the share; the text never names a local folder."""


@dataclass(frozen=True)
class MountEntry:
    device: Tuple[int, int]
    root: str
    point: str
    fstype: str
    source: str


@dataclass(frozen=True)
class Located:
    """The folder of the share root; ``device`` is ``None`` for a configured folder."""
    folder: str
    device: Optional[Tuple[int, int]] = None

    @property
    def configured(self) -> bool:
        return self.device is None


def native_unc() -> bool:
    """True when this system opens a UNC path as it is (Windows)."""
    return sys.platform == 'win32'


def _read_mounts() -> str:
    with open(MOUNT_TABLE, encoding='utf-8', errors='surrogateescape', newline='\n') as handle:
        return handle.read()


def _plain(text: str) -> str:
    """Undo the table's octal escapes (a space is ``\\040``)."""
    return _ESCAPE.sub(lambda match: chr(int(match.group(1), 8)), text)


def _entry(line: str) -> Optional[MountEntry]:
    """``id parent major:minor root point options [optional...] - type source ...``; ``None`` when it is not that."""
    fields = line.split(' ')
    try:
        dash = fields.index('-', 6)
        major, minor = fields[2].split(':')
        return MountEntry(device=(int(major), int(minor)), root=_plain(fields[3]), point=_plain(fields[4]),
                          fstype=fields[dash + 1], source=_plain(fields[dash + 2]))
    except (ValueError, IndexError):
        return None


def parse_mounts(text: str) -> Tuple[MountEntry, ...]:
    """The entries in table order, only the last one of each mount point (it is on top of the others)."""
    top = {}
    for line in text.split('\n'):
        entry = _entry(line)
        if entry is not None:
            top.pop(entry.point, None)
            top[entry.point] = entry
    return tuple(top.values())


def _parts(path: str) -> Tuple[str, ...]:
    return tuple(part for part in path.split('/') if part)


def _held(entry: MountEntry, entries: Iterable[MountEntry]) -> Tuple[str, ...]:
    """``(host, share, part, ...)`` that is mounted there, ``()`` when the source is no share.

    In rare cases the table cannot tell which folder is mounted (a part mounted first and gone again, or one
    folder name inside another of the same name). A wrong answer here ends in "not mounted" or in a checksum
    failure, never in a wrong render.
    """
    source = _parts(entry.source)
    if not entry.source.startswith('//') or len(source) < 2:
        return ()
    share, part = source[:2], source[2:]
    repeated = part and any(other.device == entry.device and _parts(other.root)[:len(part)] == part
                            for other in entries)
    return share + (() if repeated else part) + _parts(entry.root)


def _mounted(root: UncPath, entries: Tuple[MountEntry, ...]) -> Optional[Located]:
    wanted = (root.host, root.share) + root.rest
    best, best_length = None, 0
    for entry in entries:
        held = _held(entry, entries) if entry.fstype in SHARE_TYPES else ()
        if len(held) <= best_length or held[2:] != wanted[2:len(held)]:
            continue
        if [fold_component(part) for part in held[:2]] == [fold_component(part) for part in wanted[:2]]:
            best, best_length = Located(posixpath.join(entry.point, *wanted[len(held):]), entry.device), len(held)
    return best


def _mounts_on_demand(entries: Iterable[MountEntry]) -> bool:
    return any(entry.fstype == 'autofs' and not any(is_inside(entry.point, point) for point in _SYSTEM_POINTS)
               for entry in entries)


def is_inside(path: str, folder: str) -> bool:
    """``path`` is ``folder`` or below it (text of two normalized POSIX paths)."""
    return path == folder or path.startswith(folder.rstrip('/') + '/')


def refuse_folder(folder: str, cache_dir: str) -> None:
    """The rules for a configured folder, on normalized paths; raises ``ShareFolderError``."""
    if folder == '/':
        raise ShareFolderError(IS_ROOT)
    if is_inside(folder, cache_dir):
        raise ShareFolderError(IN_CACHE)
    if is_inside(cache_dir, folder):
        raise ShareFolderError(HOLDS_CACHE)


def _configured(raw: str) -> Located:
    if not raw.startswith('/') or '..' in _parts(raw):
        raise ShareFolderError(NOT_ABSOLUTE)
    folder = '/' + '/'.join(part for part in _parts(raw) if part != '.')
    refuse_folder(folder, posixpath.normpath(config_unreal.CACHE_DIR))
    return Located(folder)


def locate(root: UncPath) -> Located:
    """The folder that stands for the share ``root`` on a system without UNC paths; ``ShareFolderError``."""
    if config_unreal.SHARE_FOLDER:
        return _configured(config_unreal.SHARE_FOLDER)
    share = root.canonical
    try:
        entries = parse_mounts(_read_mounts())
    except OSError as exc:
        raise ShareFolderError(NO_TABLE.format(share=share)) from exc
    found = _mounted(root, entries)
    if found is None:
        raise ShareFolderError((ON_DEMAND if _mounts_on_demand(entries) else NOT_MOUNTED).format(share=share))
    return found


def folder_of(path: UncPath, root: Optional[UncPath] = None) -> str:
    """The path of ``path`` on this computer; ``root`` is the share root it belongs to (default: itself)."""
    if native_unc():
        return path.canonical
    root = root or path
    below: List[str] = list(path.rest[len(root.rest):])
    return posixpath.join(locate(root).folder, *below)


def description(root: UncPath) -> str:
    """The folder in use, for this worker's log only; '' when there is none."""
    try:
        return folder_of(root)
    except ShareFolderError:
        return ''
