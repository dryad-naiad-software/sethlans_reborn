# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a ``.blend`` refers to, and what of it is packed (chunk 0, items 4, 5, 16, 18).

Runs in Blender's Python. ``files()`` lists every data-block with a file
path (images, sounds, fonts, volumes, movie clips, cache files, libraries)
with its kind, its library and whether it is packed; ``disk_caches()`` the
point caches, fluid domains and Geometry Nodes bakes; ``under_resources``
says which paths lie under Blender's own ``LOCAL``/``SYSTEM`` folders,
compared by path parts as BA-PF-4 says.
"""

import os

import bpy

COLLECTIONS = [
    ("image", "images"), ("sound", "sounds"), ("font", "fonts"), ("volume", "volumes"),
    ("movie", "movieclips"), ("cache", "cache_files"), ("library", "libraries"),
]


def _packed(idb):
    if getattr(idb, "packed_file", None) is not None:
        return True
    files = getattr(idb, "packed_files", None)
    return bool(files) and len(files) > 0


def _entry(kind, idb):
    lib = getattr(idb, "library", None)
    packed = getattr(idb, "packed_file", None)
    entry = {"kind": kind, "name": idb.name, "filepath": idb.filepath, "packed": _packed(idb),
             "packed_size": packed.size if packed is not None else None,
             "library": lib.name if lib is not None else None,
             "exists": os.path.exists(bpy.path.abspath(idb.filepath.replace("<UDIM>", "1001"), library=lib))}
    for attr in ("source", "is_sequence"):
        if hasattr(idb, attr):
            entry[attr] = getattr(idb, attr)
    if kind == "image" and idb.source == "TILED":
        entry["tiles"] = [t.number for t in idb.tiles]
        entry["packed_tiles"] = len(idb.packed_files)
    return entry


def files():
    """Every data-block with a file path, in a fixed order."""
    out = []
    for kind, attr in COLLECTIONS:
        for idb in getattr(bpy.data, attr):
            if kind == "image" and idb.source in ("GENERATED", "VIEWER"):
                continue
            out.append(_entry(kind, idb))
    return out


def disk_caches():
    """Point caches, fluid domains and Geometry Nodes bakes of every object."""
    out = []
    for obj in bpy.data.objects:
        for psys in getattr(obj, "particle_systems", []):
            pc = psys.point_cache
            out.append({"kind": "point_cache", "object": obj.name, "use_disk_cache": pc.use_disk_cache,
                        "use_external": pc.use_external, "filepath": pc.filepath})
        for mod in obj.modifiers:
            if mod.type == "FLUID" and mod.fluid_type == "DOMAIN":
                out.append({"kind": "fluid", "object": obj.name,
                            "cache_directory": mod.domain_settings.cache_directory})
            if mod.type == "NODES":
                out.append({"kind": "gn_bake", "object": obj.name, "bake_directory": mod.bake_directory,
                            "bake_target": getattr(mod, "bake_target", None),
                            "bakes": [{"directory": b.directory, "bake_target": getattr(b, "bake_target", None)}
                                      for b in mod.bakes]})
    return out


def _norm(path):
    return os.path.normcase(os.path.normpath(os.path.realpath(path)))


def resource_roots():
    """Blender's own ``LOCAL`` and ``SYSTEM`` folders; an empty root is skipped (BA-PF-4)."""
    return [r for r in (bpy.utils.resource_path("LOCAL"), bpy.utils.resource_path("SYSTEM")) if r]


def under_resources(path, roots=None):
    """True when ``path`` lies under a resource root, compared by path parts."""
    if not path:
        return False
    target = _norm(path)
    for root in roots if roots is not None else resource_roots():
        base = _norm(root)
        try:
            if os.path.commonpath([base, target]) == base:
                return True
        except ValueError:  # another drive
            continue
    return False


def paths():
    """``blend_paths(absolute=True, packed=False, local=False)`` with each path's resource flag."""
    roots = resource_roots()
    found = bpy.utils.blend_paths(absolute=True, packed=False, local=False)
    return [{"path": p, "blender_own": under_resources(p, roots)} for p in found]
