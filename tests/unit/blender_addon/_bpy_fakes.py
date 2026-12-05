# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Stand-ins for the parts of ``bpy.data`` the add-on's Blender-free glue reads (no Blender).

They expose only names verified on Blender 4.2.23, 4.5.17 and 5.3.0 by the
in-Blender tests (``tests/blender_addon/in_blender/case_facts.py`` and
``case_pack.py``, which run the cache walk on real files): ``Library.filepath``,
``packed_file``; ``Object.library``,
``particle_systems``, ``modifiers``; ``Modifier.type``; ``PointCache``
``use_disk_cache``, ``use_external``, ``filepath``, ``use_library_path``,
``point_caches``; ``FluidModifier.fluid_type``, ``domain_settings.cache_directory``;
``OceanModifier.filepath``, ``is_cached``; ``MeshCacheModifier.filepath``;
``NodesModifier.bake_directory``, ``bakes``, ``bake_target`` (4.3 and newer);
``NodesModifierBake.use_custom_path``, ``directory``, ``bake_id``,
``bake_target``; ``Scene.rigidbody_world``, ``Scene.library``.

``abspath`` behaves as ``bpy.path.abspath``: a ``//`` path is joined to the
folder of the library file (``library=``) or of the open file.
"""
import os
from types import SimpleNamespace


def library(folder, name="lib.blend"):
    return SimpleNamespace(name=name, filepath=os.path.join(str(folder), name), packed_file=None)


def point_cache(disk=False, external=False, filepath='', library_path=True, items=()):
    return SimpleNamespace(use_disk_cache=disk, use_external=external, filepath=filepath,
                           use_library_path=library_path, point_caches=list(items))


def obj(name="Obj", lib=None, modifiers=(), particle_caches=()):
    systems = [SimpleNamespace(name=f"psys{i}", point_cache=c) for i, c in enumerate(particle_caches)]
    return SimpleNamespace(name=name, library=lib, modifiers=list(modifiers), particle_systems=systems)


def modifier(kind, name="Mod", **values):
    return SimpleNamespace(type=kind, name=name, **values)


def bake(bake_id=5, custom=False, directory='', target=None):
    values = dict(bake_id=bake_id, use_custom_path=custom, directory=directory)
    if target is not None:
        values['bake_target'] = target
    return SimpleNamespace(**values)


def nodes(base, bakes, target=None):
    values = dict(bake_directory=base, bakes=list(bakes))
    if target is not None:
        values['bake_target'] = target
    return modifier('NODES', **values)


def scene(name="Scene", world_cache=None):
    world = SimpleNamespace(point_cache=world_cache) if world_cache is not None else None
    return SimpleNamespace(name=name, library=None, rigidbody_world=world)


def data(blend, objects=(), scenes=None, **collections):
    """``bpy.data`` with ``filepath`` ``blend``; empty data-block collections unless given."""
    values = {name: [] for name in ('images', 'movieclips', 'cache_files', 'volumes', 'sounds', 'fonts',
                                    'libraries')}
    values.update(collections)
    return SimpleNamespace(filepath=str(blend), objects=list(objects),
                           scenes=[scene()] if scenes is None else list(scenes), **values)


def abspath_for(blend_data):
    def abspath(path, library=None):
        if not path.startswith('//'):
            return path
        start = os.path.dirname(abspath(library.filepath)) if library is not None else os.path.dirname(
            blend_data.filepath)
        return os.path.join(start, path[2:])
    return abspath


def filled(folder, *names):
    """``folder`` made, with an empty file for each of ``names`` (sub-folders made too)."""
    os.makedirs(folder, exist_ok=True)
    for name in names:
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'wb').close()
    return folder
