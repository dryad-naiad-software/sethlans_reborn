# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Path rules shared by the main-thread file lists and the packing child's
leftovers (BA-PF-4).

- ``path_key``: ``normpath`` + ``normcase``, the one form both lists are
  compared in, so PF-W6 never repeats a file PF-W2 already listed.
- ``is_under``: by path parts (``commonpath``), never a text prefix; an
  empty root contains nothing.
- ``expand_tile``: ``<UDIM>`` to the tile number, ``<UVTILE>`` to
  ``u<(n-1001)%10+1>_v<(n-1001)//10+1>``.
- ``tidy``: drops empty paths and paths under Blender's own resource roots,
  and keeps the first of each ``path_key``.
- ``names_folder``: the packing child's PF-E12 check (BA-PK-1 step 1): does
  a path name anything inside a folder, whatever form it is written in?
- ``route_problem``: why a file the scene names by its stored path cannot
  be found inside the zip of the project folder (BA-ZIP-2): an absolute
  path, or a relative one that climbs above the ``.blend``'s folder.
"""

import os
import re

ABSOLUTE_TEXT = "absolute path"
LEAVES_TEXT = "leaves the project folder"
_SEPARATORS = re.compile(r"[\\/]")


def _climb(stored, depth, folder_only):
    """The folder depth after following ``stored`` (``//`` already removed), or ``None`` once above the root."""
    parts = [part for part in _SEPARATORS.split(stored) if part not in ('', '.')]
    for part in parts[:-1] if folder_only else parts:
        depth = depth - 1 if part == '..' else depth + 1
        if depth < 0:
            return None
    return depth


def route_problem(raw, library=''):
    """``ABSOLUTE_TEXT``, ``LEAVES_TEXT`` or ``None`` for a stored path.

    ``raw`` is the path as the scene stores it, ``library`` the stored path
    of the library file it is relative to (``''`` for the open file).  A
    path is followed only through ``//`` paths and only inside the
    ``.blend``'s folder, since a zip unpacks under a folder of another name.
    An empty ``raw`` (not known) gives ``None``.
    """
    if not raw:
        return None
    depth = 0
    for stored, folder_only in ((library, True), (raw, False)):
        if not stored:
            continue
        if not stored.startswith('//'):
            return ABSOLUTE_TEXT
        depth = _climb(stored[2:], depth, folder_only)
        if depth is None:
            return LEAVES_TEXT
    return None


def path_key(path):
    """The comparison form of a path."""
    return os.path.normcase(os.path.normpath(path))


def is_under(path, root):
    """``True`` when ``path`` lies in ``root``, compared by parts after ``path_key``."""
    if not path or not root:
        return False
    path_n, root_n = path_key(path), path_key(root)
    try:
        return os.path.commonpath([path_n, root_n]) == root_n
    except ValueError:  # another drive, or a relative path against an absolute one
        return False


def expand_tile(path, number):
    """``path`` with its ``<UDIM>`` or ``<UVTILE>`` token replaced for tile ``number``."""
    offset = number - 1001
    uvtile = f"u{offset % 10 + 1}_v{offset // 10 + 1}"
    return path.replace('<UDIM>', str(number)).replace('<UVTILE>', uvtile)


def tidy(items, resource_roots=()):
    """``FileItem`` values without empty paths, Blender's own resources or repeats (first kept)."""
    roots = [root for root in resource_roots if root]
    seen = set()
    kept = []
    for item in items:
        if not item.path or any(is_under(item.path, root) for root in roots):
            continue
        key = path_key(item.path)
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)
    return tuple(kept)


def outside_folder(items, folder):
    """The items whose path is not inside ``folder`` (PF-W8)."""
    return tuple(item for item in items if not is_under(item.path, folder))


# Windows device-namespace paths (\\?\C:\..., \\.\GLOBALROOT\..., \\?\Volume{...}, \??\C:\...) are refused outright.
DEVICE_PREFIXES = ('\\\\?\\', '\\\\.\\', '\\??\\')
SHARE_PREFIX = '\\\\'


def _real_key(path):
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(path))


def _identity(path):
    """``(st_dev, st_ino)`` of ``path`` (links followed), or ``None`` when it cannot be read."""
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None
    return info.st_dev, info.st_ino


def _ancestors(path):
    """``path`` made absolute, then each parent up to its root."""
    current = os.path.abspath(path)
    while True:
        yield current
        parent = os.path.dirname(current)
        if parent == current:
            return
        current = parent


def names_folder(path, folder):
    r"""``True`` when ``path`` names ``folder`` or anything inside it (PF-E12, BA-PK-1 step 1).

    Three checks, any one refuses: a Windows device-namespace path
    (``\\?\``, ``\\.\``, ``\??\``, also written with ``/``); the text check
    (``realpath`` + ``normcase``, compared by parts); and file identity: the
    path or any of its existing parents is the folder itself (``st_dev``,
    ``st_ino``, links followed).  Identity catches what text cannot: an
    administrative share (``\\localhost\C$\...``), a link, a case difference
    on a case-insensitive file system.  A path that does not exist yet is
    checked through its parents.  Where the folder has no usable identity
    (it cannot be read, or its file system reports ``st_ino`` 0), the check
    fails closed: every share path (``\\...``) is refused.
    """
    if not path or not folder:
        return False
    spelled = path.replace('/', '\\')
    if spelled.startswith(DEVICE_PREFIXES):
        return True
    target = _identity(folder)
    no_identity = target is None or not target[1]
    if no_identity and spelled.startswith(SHARE_PREFIX):
        return True  # no identity to compare, and a share could be the folder (decided before any host lookup)
    path_key, folder_key = _real_key(path), _real_key(folder)
    try:
        if os.path.commonpath([path_key, folder_key]) == folder_key:
            return True
    except ValueError:  # another drive, or a share against a drive path
        pass
    return False if no_identity else any(_identity(candidate) == target for candidate in _ancestors(path))
