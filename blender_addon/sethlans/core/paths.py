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
"""

import os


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
