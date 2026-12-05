# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The packing child's script: a packed copy of the saved file (BA-PK-1).

The send task starts a background Blender on the saved file (``core/pack_child.py``)::

    blender --background --factory-startup --disable-autoexec --offline-mode <file.blend>
            --python-exit-code 3 --python pack_script.py -- <out.blend> <report.json> <add-on user folder>

The add-on is not enabled there (``--factory-startup``), so this script
loads ``cache_walk.py`` (beside it) and ``core/paths.py`` by path; both
import nothing from the add-on.  Steps:

1. Every path of ``blend_paths`` and of the cache walk is checked against
   the user folder with ``paths.names_folder``: a Windows device-namespace
   path, the text check (``realpath`` + ``normcase``, by path parts) and
   file identity (the path or an existing parent is the folder, by
   ``st_dev`` and ``st_ino``), so neither a share, a link, a device path nor
   a case difference slips past.  Any such path is refused (PF-E12): the
   report names it and nothing is packed or saved.
2. ``pack_all``, then ``pack_libraries``; a ``RuntimeError`` (a missing
   image, say) is kept in ``pack_errors``, the rest is still packed.
3. The leftovers: ``blend_paths`` again plus the cache walk after packing,
   with every cache path the walk knows replaced by the caches that hold
   data, plus each volume sequence (``pack_all`` keeps only its first
   frame); empty paths and Blender's own resources dropped, one entry per
   path, each with the kind of the data-block that holds it (else
   ``other``).  Paths stay in ``abspath`` form, as the main thread lists
   them, so the parent's PF-W6 never repeats a PF-W2 file.
4. The copy is saved to ``<out.blend>`` (``copy=True``): the open file on
   disk is never written.

The report is ``{"blender", "scene", "pack_errors", "leftover", "refused"}``
(at most 500 entries per list, 1024 characters per string), UTF-8 JSON.
An exception exits 3 (``--python-exit-code``), which the parent reports.
"""

import importlib.util
import json
import os
import sys

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_ENTRIES = 500
MAX_CHARS = 1024
USAGE = "pack_script.py needs: -- <out.blend> <report.json> <add-on user folder>"
# Data-block collections with a file path, and the kind of their files.
KINDS = (
    ('images', 'image'), ('movieclips', 'movie'), ('cache_files', 'cache'), ('volumes', 'volume'),
    ('sounds', 'sound'), ('fonts', 'font'), ('libraries', 'library'),
)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cache_walk = _load("sethlans_pack_cache_walk", os.path.join(HERE, "cache_walk.py"))
paths = _load("sethlans_pack_paths", os.path.join(HERE, os.pardir, "core", "paths.py"))


class Item:
    __slots__ = ('path', 'kind')

    def __init__(self, path, kind):
        self.path, self.kind = path, kind


def _cut(text):
    return text[:MAX_CHARS]


def blend_paths():
    return [path for path in bpy.utils.blend_paths(absolute=True, packed=False, local=False) if path]


def walk(after_pack):
    return cache_walk.walk(bpy.data, bpy.path.abspath, bpy.app.version, after_pack)


def refused(user_folder):
    """Step 1: the referenced paths inside the add-on's user folder (PF-E12)."""
    found = walk(False)
    every = blend_paths() + found.candidates + [entry.path for entry in found.entries]
    inside = []
    for path in every:
        if path and path not in inside and paths.names_folder(path, user_folder):
            inside.append(path)
    return inside


def kind_map():
    """``path_key`` -> the kind of the data-block that holds the path; ``linked`` for a linked one's."""
    kinds = {}
    for attr, kind in KINDS:
        for idb in getattr(bpy.data, attr):
            if not idb.filepath:
                continue
            if attr == 'libraries':
                kinds.setdefault(paths.path_key(bpy.path.abspath(idb.filepath)), kind)
                continue
            path = bpy.path.abspath(idb.filepath, library=idb.library)
            kinds.setdefault(paths.path_key(path), 'linked' if idb.library is not None else kind)
    return kinds


def leftovers(resource_roots):
    """Step 3: what stays outside the packed copy."""
    found = walk(True)
    known_caches = {paths.path_key(path) for path in found.candidates}
    items = [Item(entry.path, entry.kind) for entry in found.entries]
    items += [Item(bpy.path.abspath(vol.filepath, library=vol.library), 'volume')
              for vol in bpy.data.volumes if vol.is_sequence and vol.filepath]
    kinds = kind_map()
    for path in blend_paths():
        key = paths.path_key(path)
        if key not in known_caches:
            items.append(Item(path, kinds.get(key, 'other')))
    return paths.tidy(items, resource_roots)[:MAX_ENTRIES]


def pack(report):
    """Step 2: pack everything packable; a ``RuntimeError`` does not mean nothing was packed."""
    for operator in (bpy.ops.file.pack_all, bpy.ops.file.pack_libraries):
        try:
            operator()
        except RuntimeError as exc:
            if len(report['pack_errors']) < MAX_ENTRIES:
                report['pack_errors'].append(_cut(str(exc).strip()))


def main(argv):
    if len(argv) != 3:
        raise ValueError(USAGE)
    out_blend, report_path, user_folder = argv
    report = {'blender': _cut(bpy.app.version_string), 'scene': _cut(bpy.context.scene.name),
              'pack_errors': [], 'leftover': [], 'refused': [_cut(path) for path in refused(user_folder)][:MAX_ENTRIES]}
    if not report['refused']:
        pack(report)
        roots = (bpy.utils.resource_path('LOCAL'), bpy.utils.resource_path('SYSTEM'))
        report['leftover'] = [{'path': _cut(item.path), 'kind': item.kind} for item in leftovers(roots)]
        bpy.ops.wm.save_as_mainfile(filepath=out_blend, copy=True, compress=True, relative_remap=False)
    with open(report_path, 'w', encoding='utf-8') as handle:
        json.dump(report, handle, ensure_ascii=False)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
