# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The cache walk's rules, on stand-ins for ``bpy.data`` (BA-PF-4, BA-PK-1 steps 1 and 3).

Real Blender runs the walk in the in-Blender tests (spec tests 20 and 21);
here each owner kind, path rule and "holds data" rule stands on its own.
"""
import os
from types import SimpleNamespace

import pytest

from blender_addon.sethlans.glue import cache_walk

from . import _bpy_fakes as F

V42, V45 = (4, 2, 23), (4, 5, 17)


def walk(blend_data, version=V45, after_pack=False):
    return cache_walk.walk(blend_data, F.abspath_for(blend_data), version, after_pack)


def listed(found):
    return [(os.path.normpath(e.path), e.kind, e.packable) for e in found.entries]


@pytest.fixture
def shot(tmp_path):
    """The open file ``<tmp>/shot/shot.blend``."""
    folder = tmp_path / "shot"
    folder.mkdir()
    return folder / "shot.blend"


@pytest.mark.parametrize("cache, files, expected", [
    (F.point_cache(disk=True), True, "blendcache_shot"),
    (F.point_cache(disk=True), False, None),  # a new dynamic paint canvas: disk cache on, nothing baked
    (F.point_cache(external=True, filepath="//ext/"), True, "ext"),
    (F.point_cache(external=True, filepath=""), True, None),
    (F.point_cache(), True, None),  # a memory cache
])
def test_point_cache_listed_only_when_it_holds_files(shot, cache, files, expected):
    """BA-PF-4: a disk or external point cache is listed only when its folder holds files; never an empty path."""
    if files:
        F.filled(shot.parent / "blendcache_shot", "a_000001_00.bphys")
        F.filled(shot.parent / "ext", "a_000001_00.bphys")
    canvas = SimpleNamespace(canvas_surfaces=[SimpleNamespace(point_cache=cache)])
    found = walk(F.data(shot, [F.obj(modifiers=[F.modifier('DYNAMIC_PAINT', canvas_settings=canvas)])]))
    assert listed(found) == ([(str(shot.parent / expected), 'cache', False)] if expected else [])


@pytest.mark.parametrize("library_path, folder", [(True, ("lib", "blendcache_lib")),
                                                  (False, ("shot", "blendcache_shot"))])
def test_linked_owner_point_cache_follows_use_library_path(shot, library_path, folder):
    """BA-PF-4: a linked owner's disk cache sits beside its library, with the library's stem, when use_library_path is on."""
    lib = F.library(shot.parent.parent / "lib")
    expected = shot.parent.parent.joinpath(*folder)
    F.filled(expected, "x_000001_00.bphys")
    cache = F.point_cache(disk=True, library_path=library_path)
    found = walk(F.data(shot, [F.obj(lib=lib, particle_caches=[cache])]))
    assert listed(found) == [(str(expected), 'linked', False)]
    assert found.entries[0].reason == "used by linked file lib.blend"


def test_each_point_cache_item_is_read(shot):
    """BA-PF-4: every item of a cache's point_caches list is read, and every cache path is a candidate."""
    F.filled(shot.parent / "ext", "a.bphys")
    items = [F.point_cache(disk=True), F.point_cache(external=True, filepath="//ext/")]
    found = walk(F.data(shot, [F.obj(modifiers=[F.modifier('CLOTH', point_cache=F.point_cache(items=items))])]))
    assert listed(found) == [(str(shot.parent / "ext"), 'cache', False)]
    expected = {str(shot.parent / "ext"), str(shot.parent / "blendcache_shot")}
    assert {os.path.normpath(p) for p in found.candidates} == expected


@pytest.mark.parametrize("mod, data_in, expected", [
    (F.modifier('FLUID', fluid_type='DOMAIN', domain_settings=SimpleNamespace(cache_directory="//fluid/")),
     "fluid/data/x.vdb", "fluid"),
    (F.modifier('FLUID', fluid_type='DOMAIN', domain_settings=SimpleNamespace(cache_directory="//fluid/")),
     None, None),  # Blender's default cache folder, never baked
    (F.modifier('FLUID', fluid_type='FLOW'), "fluid/data/x.vdb", None),
    (F.modifier('OCEAN', filepath="//ocean/", is_cached=True), None, "ocean"),
    (F.modifier('OCEAN', filepath="//ocean/", is_cached=False), "ocean/x.exr", None),
    (F.modifier('MESH_CACHE', filepath="//anim.pc2"), None, "anim.pc2"),
    (F.modifier('MESH_CACHE', filepath=""), None, None),
])
def test_modifier_caches(shot, mod, data_in, expected):
    """BA-PF-4: fluid caches with files, baked Ocean modifiers (is_cached) and non-empty Mesh Cache files are listed."""
    if data_in:
        F.filled(shot.parent, data_in)
    found = walk(F.data(shot, [F.obj(modifiers=[mod])]))
    assert listed(found) == ([(str(shot.parent / expected), 'cache', False)] if expected else [])


@pytest.mark.parametrize("bake_target, mod_target, is_listed", [
    ('DISK', 'PACKED', True), ('INHERIT', 'DISK', True), ('INHERIT', 'INHERIT', False), ('PACKED', 'DISK', False),
])
def test_bake_effective_target(shot, bake_target, mod_target, is_listed):
    """BA-PF-4: a bake's effective target is its own, else the modifier's, else PACKED; only DISK is a disk bake."""
    F.filled(shot.parent / "bakes" / "5", "meta/1.json")
    mod = F.nodes("//bakes/", [F.bake(5, target=bake_target)], target=mod_target)
    found = walk(F.data(shot, [F.obj(modifiers=[mod])]))
    assert listed(found) == ([(str(shot.parent / "bakes" / "5"), 'cache', True)] if is_listed else [])


@pytest.mark.parametrize("version, linked, custom, after_pack, expected", [
    (V42, False, False, False, ('cache', False)),  # 4.2 has no bake_target and packs no bake
    (V45, False, True, False, ('cache', True)),  # the bake's own folder (use_custom_path); pack_all packs it
    (V45, False, False, True, ('cache', False)),  # still on disk after pack_all: a leftover
    (V45, True, False, False, ('linked', False)),  # pack_all never packs a linked object's bake
])
def test_bake_folder_kind_and_packable(shot, version, linked, custom, after_pack, expected):
    """BA-PF-4: where a disk bake is, its kind, and whether pack_all will pack it."""
    lib = F.library(shot.parent.parent / "lib") if linked else None
    root = shot.parent.parent / "lib" if linked else shot.parent
    folder = root / ("own" if custom else os.path.join("bakes", "7"))
    F.filled(folder, "meta/1.json")
    target = None if version == V42 else 'DISK'
    mod = F.nodes("//bakes/", [F.bake(7, custom=custom, directory="//own/", target=target)], target=target)
    found = walk(F.data(shot, [F.obj(lib=lib, modifiers=[mod])]), version, after_pack)
    assert listed(found) == [(str(folder), *expected)]


def test_rigid_body_world_cache(shot):
    """BA-PF-4: the rigid body world's point cache is read; a scene without one is skipped."""
    F.filled(shot.parent / "blendcache_shot", "r_000001_00.bphys")
    scenes = [F.scene("Empty"), F.scene("Physics", F.point_cache(disk=True))]
    found = walk(F.data(shot, scenes=scenes))
    assert listed(found) == [(str(shot.parent / "blendcache_shot"), 'cache', False)]


@pytest.mark.parametrize("base, raw", [("//", "//7"), ("//bakes", "//bakes/7"), ("//bakes/", "//bakes/7"),
                                       ("//bakes" + chr(92), "//bakes" + chr(92) + "7")])
def test_bake_raw_keeps_a_relative_directory_relative(base, raw):
    """BA-ZIP-1: a bake folder's stored path is ``<bake_directory>/<id>``; ``//`` must not become ``/7``."""
    assert cache_walk.bake_raw(base, 7) == raw
