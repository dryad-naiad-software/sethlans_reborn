# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene's files for the pre-flight, read from ``bpy.data`` (BA-PF-3, BA-PF-4).

``file_lists(data, abspath, version, resource_roots)`` returns three tuples of
``FileItem`` with absolute paths:

- ``missing`` (PF-W1): not packed and not on disk; a ``TILED`` image is
  checked tile by tile, with ``<UDIM>``/``<UVTILE>`` expanded;
- ``unpackable`` (PF-W2): files that stay outside the packed copy: image
  sequences and movies, movie clips, cache files, volume sequences (only the
  first frame would be packed), the files of linked data-blocks (kind
  ``linked``: ``pack_all`` skips them and ``pack_libraries`` packs the
  library, not the files it names), and the disk caches of the cache walk;
- ``packable`` (PF-W8): the external files packing will put into the copy.

A file the zip of the project folder could not carry is marked in its
reason (``paths.route_problem``): "; absolute path" when the scene stores
it (or its library) by an absolute path, "; leaves the project folder" when
its ``//`` path climbs above the ``.blend``'s folder.

Packed items are skipped.  Each list drops empty paths and paths under
Blender's own resource folders, and keeps one entry per path
(``paths.tidy``).  ``data`` and ``abspath`` are ``bpy.data`` and
``bpy.path.abspath``; nothing here imports ``bpy``.
"""

import os

from ..core.facts import FileItem
from ..core.paths import expand_tile, route_problem, tidy
from . import cache_walk

SKIPPED_SOURCES = frozenset({'GENERATED', 'VIEWER'})
REASONS = {
    'SEQUENCE': "image sequence", 'MOVIE': "movie", 'clip': "movie clip", 'cache': "cache file",
    'volume': "only the first frame would be packed", 'missing': "missing",
}


def is_packed(idb):
    """``True`` when the data-block's file is packed (``packed_file``, or an image's ``packed_files``: UDIM tiles)."""
    if idb.packed_file is not None:
        return True
    files = getattr(idb, 'packed_files', None)  # images only
    return files is not None and len(files) > 0


class _Lists:
    def __init__(self, abspath):
        self.abspath = abspath
        self.missing, self.unpackable, self.packable = [], [], []

    def _reason(self, reason, raw, library):
        problem = route_problem(raw, library.filepath if library is not None else '')
        return f"{reason}; {problem}" if problem else reason

    def missing_or(self, path, kind):
        """``True`` (and listed as missing) when ``path`` is not on disk."""
        if os.path.exists(path):
            return False
        self.missing.append(FileItem(path, kind, REASONS['missing']))
        return True

    def packed_later(self, path, kind, library, raw):
        """A file ``pack_all`` packs, unless it belongs to a linked data-block."""
        if self.missing_or(path, kind):
            return
        if library is not None:
            reason = cache_walk.LINKED_REASON.format(library=library.name)
            self.unpackable.append(FileItem(path, cache_walk.KIND_LINKED, self._reason(reason, raw, library)))
        else:
            self.packable.append(FileItem(path, kind, ''))

    def never_packed(self, path, kind, reason, library, raw):
        """A file packing leaves out whatever its owner."""
        if self.missing_or(path, kind):
            return
        if library is not None:
            kind, reason = cache_walk.KIND_LINKED, cache_walk.LINKED_REASON.format(library=library.name)
        self.unpackable.append(FileItem(path, kind, self._reason(reason, raw, library)))

    def path_of(self, idb):
        raw = idb.filepath
        return raw, (self.abspath(raw, library=idb.library) if raw else '')


def _images(lists, images):
    for img in images:
        if img.source in SKIPPED_SOURCES or is_packed(img):
            continue
        raw, path = lists.path_of(img)
        if not path:
            continue
        if img.source == 'TILED':
            for tile in img.tiles:
                lists.packed_later(expand_tile(path, tile.number), 'image', img.library, raw)
        elif img.source in ('SEQUENCE', 'MOVIE'):
            lists.never_packed(path, 'image', REASONS[img.source], img.library, raw)
        else:
            lists.packed_later(path, 'image', img.library, raw)


def _always_outside(lists, items, kind, reason):
    for idb in items:
        raw, path = lists.path_of(idb)
        if path:
            lists.never_packed(path, kind, reason, idb.library, raw)


def _packable(lists, items, kind):
    for idb in items:
        if is_packed(idb):
            continue
        raw, path = lists.path_of(idb)
        if path and not raw.startswith('<'):  # a font's '<builtin>'
            lists.packed_later(path, kind, idb.library, raw)


def _volumes(lists, volumes):
    for vol in volumes:
        raw, path = lists.path_of(vol)
        if not path:
            continue
        if vol.is_sequence:  # reported packed by pack_all, but only one frame is kept
            lists.never_packed(path, 'volume', REASONS['volume'], vol.library, raw)
        elif not is_packed(vol):
            lists.packed_later(path, 'volume', vol.library, raw)


def _libraries(lists, libraries):
    for lib in libraries:
        if is_packed(lib) or not lib.filepath:
            continue
        path = lists.abspath(lib.filepath)
        if not lists.missing_or(path, 'library'):
            lists.packable.append(FileItem(path, 'library', ''))


def _caches(lists, found):
    for entry in found.entries:
        if entry.packable:
            lists.packable.append(FileItem(entry.path, entry.kind, ''))
        elif not lists.missing_or(entry.path, entry.kind):
            problem = route_problem(entry.raw, entry.anchor)
            reason = f"{entry.reason}; {problem}" if problem else entry.reason
            lists.unpackable.append(FileItem(entry.path, entry.kind, reason))


def file_lists(data, abspath, version, resource_roots=()):
    """``(missing, unpackable, packable)`` for ``SceneFacts`` (see the module text)."""
    lists = _Lists(abspath)
    _images(lists, data.images)
    _always_outside(lists, data.movieclips, 'movie', REASONS['clip'])
    _always_outside(lists, data.cache_files, 'cache', REASONS['cache'])
    _volumes(lists, data.volumes)
    _packable(lists, data.sounds, 'sound')
    _packable(lists, data.fonts, 'font')
    _libraries(lists, data.libraries)
    _caches(lists, cache_walk.walk(data, abspath, version))
    return tuple(tidy(items, resource_roots) for items in (lists.missing, lists.unpackable, lists.packable))
