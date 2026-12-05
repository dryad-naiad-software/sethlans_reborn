# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Disk caches and bakes, read from ``bpy.data`` (BA-PF-4, BA-PK-1 steps 1 and 3).

``bpy.utils.blend_paths`` misses point caches and Geometry Nodes bakes on
Blender 4.2 and 4.5, so the scene facts (main thread) and the packing child
both use this walk.  The child loads this file by path, with the add-on not
enabled, so it imports nothing from the add-on and gets ``bpy``'s pieces as
arguments: ``walk(bpy.data, bpy.path.abspath, bpy.app.version)``.

Owners: particle systems, cloth and soft body modifiers, dynamic paint
canvas surfaces, the rigid body world (each ``point_cache`` and its
``point_caches`` items); fluid domains (``cache_directory``); baked Ocean
modifiers (``filepath``); Mesh Cache modifiers (``filepath``); Geometry Nodes
bakes.  Paths are resolved against the owner's file: a linked owner's
against its library's (``bpy.path.abspath(path, library=...)``); a point
cache on a linked owner only with ``use_library_path`` on, and its
``blendcache_<stem>`` folder then takes the library's stem.

A cache is listed only when it holds data, since several defaults point at
folders that never hold any: a new dynamic paint canvas has
``use_disk_cache`` on, and a fluid domain's ``cache_directory`` and an
Ocean's ``filepath`` point into Blender's session temp folder.  So: files
present for point caches, fluid caches and bakes; ``is_cached`` for Ocean;
a non-empty path for Mesh Cache.  Empty paths are never listed.

``Walk.entries`` are the listed caches; ``Walk.candidates`` every cache path
found, with data or not (the child refuses any inside the add-on's user
folder, PF-E12, and drops them from ``blend_paths`` before adding the
listed ones back).
"""

import os

KIND_CACHE = 'cache'
KIND_LINKED = 'linked'
CACHE_REASON = "disk cache"
BAKE_REASON = "Geometry Nodes bake on disk"
LINKED_REASON = "used by linked file {library}"
# Blender 4.3 added ``bake_target`` and packing of Geometry Nodes bakes (``pack_all``).
BAKE_TARGET_VERSION = (4, 3, 0)
CACHE_FOLDER_PREFIX = "blendcache_"


class Entry:
    """One listed cache: ``path`` (absolute), ``kind``, ``reason``, ``owner`` and ``packable``.

    ``packable`` is ``True`` only for a local object's Geometry Nodes disk
    bake before packing on Blender 4.3 and newer: ``pack_all`` packs it.
    ``raw`` is the path as stored (``//blendcache_<stem>`` for the implied
    point cache folder), ``anchor`` the stored path of the library file it
    is relative to (``''`` for the open file), ``tree`` whether it names a
    folder (every cache but a Mesh Cache file).
    """

    __slots__ = ('path', 'kind', 'reason', 'owner', 'packable', 'raw', 'anchor', 'tree')

    def __init__(self, path, kind, reason, owner, packable=False, raw='', anchor='', tree=True):
        self.path, self.kind, self.reason, self.owner, self.packable = path, kind, reason, owner, packable
        self.raw, self.anchor, self.tree = raw, anchor, tree

    def __repr__(self):
        return f"Entry({self.path!r}, {self.kind!r}, packable={self.packable})"


class Walk:
    """The result: ``entries`` (caches holding data) and ``candidates`` (every cache path)."""

    def __init__(self):
        self.entries = []
        self.candidates = []

    def candidate(self, path):
        if path:
            self.candidates.append(path)
        return path


def has_files(folder, recursive=False):
    """``True`` when ``folder`` is a directory holding at least one file (in sub-folders too when ``recursive``)."""
    if not folder or not os.path.isdir(folder):
        return False
    if not recursive:
        try:
            with os.scandir(folder) as entries:
                return any(entry.is_file() for entry in entries)
        except OSError:
            return False
    return any(files for _root, _dirs, files in os.walk(folder))


def bake_raw(directory, bake_id):
    """The stored form of a bake's folder, ``<bake_directory>/<bake_id>`` (a ``//`` directory stays relative)."""
    return directory + ('' if directory.endswith(('/', '\\')) else '/') + str(bake_id)


class _Walker:
    def __init__(self, data, abspath, version, after_pack):
        self.data = data
        self.abspath = abspath
        self.has_bake_target = tuple(version[:3]) >= BAKE_TARGET_VERSION
        self.after_pack = after_pack
        self.result = Walk()

    def add(self, path, library, owner, stored, reason=CACHE_REASON, packable=False, tree=True):
        """List a cache; ``stored`` is ``(raw path, the library it is resolved against or None)``."""
        path = os.path.normpath(path)  # lexical only (no realpath), as both lists are compared
        if library is not None:
            kind, reason = KIND_LINKED, LINKED_REASON.format(library=library.name)
        else:
            kind = KIND_CACHE
        raw, anchor = stored
        self.result.entries.append(Entry(path, kind, reason, owner, packable, raw,
                                         anchor.filepath if anchor is not None else '', tree))

    def resolve(self, path, library):
        return self.abspath(path, library=library) if path else ''

    # --- point caches ---------------------------------------------------

    def cache_folder(self, library):
        """``(blendcache_<stem> beside the library file or the open file, its stored form)``."""
        base = self.abspath(library.filepath) if library is not None else self.data.filepath
        if not base:
            return '', ''
        name = os.path.basename(base)
        stem = name[:-6] if len(name) > 6 else name  # Blender drops the last 6 characters (".blend")
        return os.path.join(os.path.dirname(base), CACHE_FOLDER_PREFIX + stem), "//" + CACHE_FOLDER_PREFIX + stem

    def point_cache(self, cache, owner_library, owner):
        """A point cache and each item of its ``point_caches`` list."""
        items = list(cache.point_caches) or [cache]
        for item in items:
            library = owner_library if owner_library is not None and item.use_library_path else None
            external = self.result.candidate(self.resolve(item.filepath, library))
            folder, folder_raw = self.cache_folder(library)
            self.result.candidate(folder)
            if item.use_external:
                if has_files(external):
                    self.add(external, owner_library, owner, (item.filepath, library))
            elif item.use_disk_cache and has_files(folder):
                self.add(folder, owner_library, owner, (folder_raw, library))

    # --- modifiers ------------------------------------------------------

    def fluid(self, mod, library, owner):
        if mod.fluid_type != 'DOMAIN':
            return
        raw = mod.domain_settings.cache_directory
        folder = self.result.candidate(self.resolve(raw, library))
        if has_files(folder, recursive=True):
            self.add(folder, library, owner, (raw, library))

    def ocean(self, mod, library, owner):
        path = self.result.candidate(self.resolve(mod.filepath, library))
        if path and mod.is_cached:
            self.add(path, library, owner, (mod.filepath, library))

    def mesh_cache(self, mod, library, owner):
        path = self.result.candidate(self.resolve(mod.filepath, library))
        if path:
            self.add(path, library, owner, (mod.filepath, library), tree=False)

    def dynamic_paint(self, mod, library, owner):
        canvas = mod.canvas_settings
        if canvas is not None:
            for surface in canvas.canvas_surfaces:
                self.point_cache(surface.point_cache, library, owner)

    def bake_target(self, mod, bake):
        """The effective target: the bake's own, else the modifier's, else ``PACKED``; ``DISK`` before 4.3."""
        if not self.has_bake_target:
            return 'DISK'
        for target in (bake.bake_target, mod.bake_target):
            if target != 'INHERIT':
                return target
        return 'PACKED'

    def nodes(self, mod, library, owner):
        """Geometry Nodes bakes stored on disk: ``directory`` with ``use_custom_path``, else ``<bake_directory>/<bake_id>``."""
        base = self.result.candidate(self.resolve(mod.bake_directory, library))
        for bake in mod.bakes:
            own = self.result.candidate(self.resolve(bake.directory, library))
            folder = own if bake.use_custom_path else (os.path.join(base, str(bake.bake_id)) if base else '')
            self.result.candidate(folder)
            if self.bake_target(mod, bake) != 'DISK' or not has_files(folder, recursive=True):
                continue
            packable = self.has_bake_target and library is None and not self.after_pack
            raw = bake.directory if bake.use_custom_path else bake_raw(mod.bake_directory, bake.bake_id)
            self.add(folder, library, owner, (raw, library), BAKE_REASON, packable)

    def modifier(self, mod, library, owner):
        kind = mod.type
        if kind in ('CLOTH', 'SOFT_BODY'):
            self.point_cache(mod.point_cache, library, owner)
        elif kind == 'DYNAMIC_PAINT':
            self.dynamic_paint(mod, library, owner)
        elif kind == 'FLUID':
            self.fluid(mod, library, owner)
        elif kind == 'OCEAN':
            self.ocean(mod, library, owner)
        elif kind == 'MESH_CACHE':
            self.mesh_cache(mod, library, owner)
        elif kind == 'NODES':
            self.nodes(mod, library, owner)

    # --- owners ---------------------------------------------------------

    def run(self):
        for obj in self.data.objects:
            library = obj.library
            for psys in obj.particle_systems:
                self.point_cache(psys.point_cache, library, f"{obj.name}/{psys.name}")
            for mod in obj.modifiers:
                self.modifier(mod, library, f"{obj.name}/{mod.name}")
        for scene in self.data.scenes:
            world = scene.rigidbody_world
            if world is not None:
                self.point_cache(world.point_cache, scene.library, f"{scene.name}/rigid body world")
        return self.result


def walk(data, abspath, version, after_pack=False):
    """Every disk cache and bake of ``data`` (``bpy.data``); see the module text.

    ``abspath`` is ``bpy.path.abspath``; ``version`` is ``bpy.app.version``;
    ``after_pack`` is ``True`` in the child after ``pack_all``, where a local
    Geometry Nodes bake still on disk is a leftover, not ``packable``.
    """
    return _Walker(data, abspath, version, after_pack).run()
