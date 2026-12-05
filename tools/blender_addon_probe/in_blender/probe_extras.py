# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe step ``extras``: a scratch ``extras.blend`` with the kinds the fixtures leave out (chunk 0, items 4, 5).

::

    blender --background --factory-startup --python probe_extras.py -- <folder> <result.json>

Writes ``<folder>/extras.blend`` holding, each by a ``//`` path: a sound, a
font, a movie (as a movie clip and as a ``MOVIE`` image), a single-file
volume and a volume sequence (from a tiny smoke bake), a fluid domain with
its cache folder, a Geometry Nodes bake on disk, an external point cache and
an Alembic cache file. Nothing here is committed; a kind that cannot be
built on this version is recorded with its error and left out.
"""

import json
import shutil
import sys
import wave
from pathlib import Path

import bpy


def rel(path):
    return "//" + Path(path).relative_to(Path(bpy.data.filepath).parent).as_posix()


def add_sound(folder):
    path = folder / "media" / "tone.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\x00\x10" * 800)
    snd = bpy.data.sounds.load(str(path))
    snd.filepath = rel(path)
    snd.use_fake_user = True


def add_font(folder):
    src = Path(bpy.utils.resource_path("LOCAL")) / "datafiles" / "fonts" / "DejaVuSansMono.woff2"
    path = folder / "media" / "font.woff2"
    shutil.copyfile(src, path)
    font = bpy.data.fonts.load(str(path))
    font.filepath = rel(path)
    font.use_fake_user = True


def add_movie(folder):
    """Render two 16 x 16 frames to an MP4, then use it as a movie clip and a movie image."""
    src = bpy.data.scenes.new("MovieSrc")
    src.render.resolution_x = src.render.resolution_y = 16
    src.frame_start, src.frame_end = 1, 2
    seq = src.sequence_editor_create()
    strips = seq.strips if hasattr(seq, "strips") else seq.sequences
    try:
        strips.new_effect("Colour", "COLOR", 1, frame_start=1, frame_end=3)  # 4.x
    except TypeError:
        strips.new_effect("Colour", "COLOR", 1, frame_start=1, length=2)  # 5.x
    settings = src.render.image_settings
    if hasattr(settings, "media_type"):
        settings.media_type = "VIDEO"
    settings.file_format = "FFMPEG"
    src.render.ffmpeg.format, src.render.ffmpeg.codec = "MPEG4", "H264"
    src.render.filepath = str(folder / "media" / "clip_")
    with bpy.context.temp_override(scene=src):
        bpy.ops.render.render(animation=True, scene=src.name)
    movie = next((folder / "media").glob("clip_*"))
    clip = bpy.data.movieclips.load(str(movie))
    clip.filepath = rel(movie)
    clip.use_fake_user = True
    img = bpy.data.images.load(str(movie))
    img.filepath = rel(movie)
    img.use_fake_user = True
    bpy.data.scenes.remove(src)


def add_fluid(folder):
    """A tiny smoke bake: the domain keeps ``//fluidcache/``; its ``.vdb`` becomes two volumes."""
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_cube_add(size=2)
    dom = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=0.5)
    flow = bpy.context.active_object
    mod = dom.modifiers.new("Fluid", "FLUID")
    mod.fluid_type = "DOMAIN"
    dset = mod.domain_settings
    dset.domain_type, dset.resolution_max, dset.cache_directory = "GAS", 8, "//fluidcache/"
    dset.cache_data_format = "OPENVDB"
    fmod = flow.modifiers.new("Fluid", "FLUID")
    fmod.fluid_type = "FLOW"
    fmod.flow_settings.flow_type = "SMOKE"
    with bpy.context.temp_override(active_object=dom, object=dom, scene=scene):
        bpy.ops.fluid.bake_all()
    vdb = next((folder / "fluidcache" / "data").glob("*.vdb"))
    single = bpy.data.volumes.new("VolSingle")
    single.filepath = rel(vdb)
    single.use_fake_user = True
    seq_dir = folder / "vdbseq"
    seq_dir.mkdir(exist_ok=True)
    for frame in (1, 2):
        shutil.copyfile(vdb, seq_dir / ("v_%04d.vdb" % frame))
    seq = bpy.data.volumes.new("VolSeq")
    seq.filepath = "//vdbseq/v_0001.vdb"
    seq.is_sequence = True
    seq.frame_start, seq.frame_duration = 1, 2  # as a real two-frame sequence
    seq.use_fake_user = True


GN_BAKED, GN_LIVE = 21, 5  # grid vertices per side when baked, and after the bake


def add_gn_bake(folder):
    """A Grid node baked through a Bake node to ``//gnbake/``, then made smaller.

    The bake holds 21 x 21 = 441 vertices; the node tree afterwards makes
    5 x 5 = 25. Opened alone, the object shows 441 when the bake travelled
    in the file and 25 when Blender fell back to the live tree.
    """
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.active_object
    obj.name = "GNBake"
    group = bpy.data.node_groups.new("BakeProbe", "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    grid, gout = group.nodes.new("GeometryNodeMeshGrid"), group.nodes.new("NodeGroupOutput")
    grid.inputs["Vertices X"].default_value = grid.inputs["Vertices Y"].default_value = GN_BAKED
    bake = group.nodes.new("GeometryNodeBake")
    if len(bake.bake_items) == 0:  # 5.x starts a Bake node with no items
        bake.bake_items.new("GEOMETRY", "Geometry")
    group.links.new(grid.outputs["Mesh"], bake.inputs[0])
    group.links.new(bake.outputs[0], gout.inputs[0])
    mod = obj.modifiers.new("GN", "NODES")
    mod.node_group = group
    mod.bake_directory = "//gnbake/"
    if hasattr(mod, "bake_target"):  # 4.3 and newer; 5.x packs bakes into the .blend by default
        mod.bake_target = "DISK"
    with bpy.context.temp_override(object=obj, active_object=obj):
        bpy.ops.object.geometry_node_bake_single(session_uid=obj.session_uid, modifier_name=mod.name,
                                                 bake_id=mod.bakes[0].bake_id)
    grid.inputs["Vertices X"].default_value = grid.inputs["Vertices Y"].default_value = GN_LIVE
    root = folder / "gnbake"
    INFO["gn_bake_files"] = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    INFO["gn_bake_vertices"] = {"baked": GN_BAKED * GN_BAKED, "live": GN_LIVE * GN_LIVE}


def add_external_point_cache(_folder):
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.active_object
    obj.modifiers.new("Particles", "PARTICLE_SYSTEM")
    cache = obj.particle_systems[0].point_cache
    cache.use_external = True
    cache.filepath = "//extcache/"


def add_alembic(folder):
    path = folder / "cache" / "c.abc"
    path.parent.mkdir(exist_ok=True)
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.active_object
    for frame, x in ((1, 0.0), (2, 1.0)):  # animated, so the import keeps reading the cache file
        obj.location.x = x
        obj.keyframe_insert("location", index=0, frame=frame)
    bpy.ops.wm.alembic_export(filepath=str(path), start=1, end=2, selected=True)
    bpy.ops.wm.alembic_import(filepath=str(path))
    cache = bpy.data.cache_files[-1]
    cache.filepath = rel(path)


INFO = {}
BUILDERS = [add_sound, add_font, add_movie, add_fluid, add_gn_bake, add_external_point_cache, add_alembic]


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    folder, result_path = Path(argv[0]).resolve(), Path(argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "extras.blend"))
    built = {}
    for build in BUILDERS:
        try:
            build(folder)
            built[build.__name__] = "ok"
        except Exception as exc:  # a kind this version cannot build is recorded, not fatal
            built[build.__name__] = "%s: %s" % (type(exc).__name__, exc)
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "extras.blend"), relative_remap=False)
    result = {"blender": bpy.app.version_string, "built": built, **INFO,
              "paths": bpy.utils.blend_paths(absolute=False, packed=False, local=False)}
    result_path.write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":  # Blender runs --python scripts as __main__; the add-on tests import the builders
    main()
