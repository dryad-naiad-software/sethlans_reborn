# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The packing child's leftovers: what stays outside the packed copy (BA-PK-1 step 3, BA-ZIP).

The child loads this file by path (the add-on is not enabled there), so it
imports nothing from the add-on and gets ``bpy``'s pieces and the add-on's
``core/paths.py`` as arguments::

    collect(bpy.data, bpy.path.abspath, blend_paths, cache_walk_result, resource_roots, paths)

Each leftover is a report entry ``{"path", "kind", "raw", "library",
"sequence", "tree"}``:

- ``path``: absolute and normalized (``os.path.normpath``);
- ``kind``: the data-block's kind (``image``, ``movie``, ``cache``,
  ``volume``, ``font``, ``library``, ``strip``), ``linked`` for a linked
  one's, else ``other``;
- ``raw``: the path as stored (``''`` when not known), ``library`` the
  stored path of the library file it is relative to (``''`` for the open
  file), so the parent can tell an absolute path or one that leaves the
  project folder;
- ``sequence``: ``"image"`` (an image or movie clip sequence, a tiled
  image, a numbered strip: frames match on the last digit run), ``"frame"``
  (a volume or cache file sequence: digits right before the extension) or
  ``""`` (one file);
- ``tree``: the path names a cache folder, taken whole.

Sources: unpacked data-blocks (images other than generated and viewer,
movie clips, cache files, fonts, libraries; volume sequences even when
reported packed, since only their first frame is), sequencer image and
movie strips (a strip of one numbered sequence is one entry, its first
element), the cache walk's entries, then any other ``blend_paths`` path.
Sounds and sound strips are skipped: frame renders never read them.  At
most ``MAX_ENTRIES``; ``truncated`` says when more were cut.
"""

import os
import re

MAX_ENTRIES = 500
MAX_CHARS = 1024
SKIPPED_SOURCES = frozenset({'GENERATED', 'VIEWER'})
SEQ_IMAGE, SEQ_FRAME = "image", "frame"
_LAST_DIGITS = re.compile(r"[0-9]+(?=[^0-9]*$)")


class Leftover:
    __slots__ = ('path', 'kind', 'raw', 'library', 'sequence', 'tree')

    def __init__(self, path, kind, raw, library, sequence='', tree=False):
        self.path, self.kind, self.raw, self.library = os.path.normpath(path), kind, raw, library
        self.sequence, self.tree = sequence, tree

    def report(self, cut):
        return {'path': cut(self.path), 'kind': self.kind, 'raw': cut(self.raw), 'library': cut(self.library),
                'sequence': self.sequence, 'tree': self.tree}


def is_packed(idb):
    if getattr(idb, 'packed_file', None) is not None:
        return True
    files = getattr(idb, 'packed_files', None)  # images only (UDIM tiles)
    return files is not None and len(files) > 0


def sequence_key(name):
    """``(text before, text after)`` the last digit run of a file name, ``None`` without digits."""
    stem, dot, ext = name.rpartition('.')
    stem, ext = (stem, dot + ext) if dot else (name, '')
    match = _LAST_DIGITS.search(stem)
    return None if match is None else (stem[:match.start()], stem[match.end():] + ext)


class _Collect:
    def __init__(self, data, abspath, path_key):
        self.data, self.abspath, self.path_key = data, abspath, path_key
        self.items, self.covered = [], set()

    def cover(self, path):
        if path:
            self.covered.add(self.path_key(path))

    def add(self, path, kind, raw, library, sequence='', tree=False):
        self.cover(path)
        library_raw = library.filepath if library is not None else ''
        self.items.append(Leftover(path, 'linked' if library is not None else kind, raw, library_raw, sequence, tree))

    def block(self, idb, kind, sequence='', keep_packed=False):
        raw = idb.filepath
        if not raw or raw.startswith('<'):  # a font's '<builtin>'
            return
        path = self.abspath(raw, library=idb.library)
        self.cover(path)
        if keep_packed or not is_packed(idb):
            self.add(path, kind, raw, idb.library, sequence)

    def blocks(self):
        data = self.data
        for img in data.images:
            if img.source not in SKIPPED_SOURCES:
                self.block(img, 'image', SEQ_IMAGE if img.source in ('SEQUENCE', 'TILED') else '')
        for clip in data.movieclips:
            self.block(clip, 'movie', SEQ_IMAGE if clip.source == 'SEQUENCE' else '')
        for cache in data.cache_files:
            self.block(cache, 'cache', SEQ_FRAME if cache.is_sequence else '')
        for vol in data.volumes:
            self.block(vol, 'volume', SEQ_FRAME if vol.is_sequence else '', keep_packed=vol.is_sequence)
        for font in data.fonts:
            self.block(font, 'font')

    def sounds_and_libraries(self):
        data = self.data
        for sound in data.sounds:
            if sound.filepath:
                self.cover(self.abspath(sound.filepath, library=sound.library))
        for lib in data.libraries:
            if lib.filepath:
                self.cover(self.abspath(lib.filepath))
                if not is_packed(lib):
                    self.add(self.abspath(lib.filepath), 'library', lib.filepath, None)

    def image_strip(self, strip, library):
        names = [element.filename for element in strip.elements]
        if not names:
            return
        joined = [strip.directory + name for name in names]
        for raw in joined:
            self.cover(self.abspath(raw, library=library))
        self.cover(self.abspath(strip.directory, library=library))
        keys = {sequence_key(name) for name in names}
        if len(names) > 1 and len(keys) == 1 and None not in keys:
            self.add(self.abspath(joined[0], library=library), 'strip', joined[0], library, SEQ_IMAGE)
            return
        for raw in joined:
            self.add(self.abspath(raw, library=library), 'strip', raw, library)

    def strips(self):
        for scene in self.data.scenes:
            editor = scene.sequence_editor
            if editor is None:
                continue
            # 4.4 added strips_all; 4.2 has only sequences_all, 5.0 only strips_all.
            every = getattr(editor, 'strips_all', None)
            for strip in every if every is not None else editor.sequences_all:
                if strip.type == 'IMAGE':
                    self.image_strip(strip, scene.library)
                elif strip.type == 'MOVIE' and strip.filepath:
                    self.add(self.abspath(strip.filepath, library=scene.library), 'strip', strip.filepath,
                             scene.library)
                elif strip.type == 'SOUND' and strip.sound is not None and strip.sound.filepath:
                    self.cover(self.abspath(strip.sound.filepath, library=strip.sound.library))


def collect(data, abspath, blend_paths, found, resource_roots, paths):
    """``(leftover report entries, truncated)``; see the module text.

    ``blend_paths`` is ``bpy.utils.blend_paths(absolute=True, packed=False,
    local=False)`` after packing; ``found`` the cache walk after packing.
    """
    run = _Collect(data, abspath, paths.path_key)
    run.blocks()
    run.sounds_and_libraries()
    run.strips()
    for candidate in found.candidates:
        run.cover(candidate)
    for entry in found.entries:
        run.items.append(Leftover(entry.path, entry.kind, entry.raw, entry.anchor, '', entry.tree))
    for path in blend_paths:
        if path and paths.path_key(path) not in run.covered:
            run.items.append(Leftover(path, 'other', '', ''))
    kept = paths.tidy(run.items, resource_roots)
    fits = [item for item in kept if len(item.path) <= MAX_CHARS and len(item.raw) <= MAX_CHARS
            and len(item.library) <= MAX_CHARS]
    # An over-long path, raw or library is dropped, never cut (a cut one could name another file); the parent shows PF-W2.
    return fits[:MAX_ENTRIES], len(fits) > MAX_ENTRIES or len(fits) < len(kept)
