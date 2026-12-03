# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene pieces of the add-on fixtures (Blender add-on spec, chunk 0).

They run in Blender's Python (4.2 and 4.5) from ``make_fixtures.py``:
images by ``//`` path, an emission material, a linked library, a particle
point cache baked to disk and a compositor File Output node.
"""

from pathlib import Path

import bpy


def add_image(rel_path, source, fake_user=True):
    """An image of ``source`` at the ``//`` path ``rel_path`` (no absolute path stored)."""
    img = bpy.data.images.new(Path(rel_path.replace("<UDIM>", "1001")).name, 4, 4)
    img.source = source
    img.filepath = rel_path
    img.use_fake_user = fake_user
    if (img.source, img.filepath) != (source, rel_path):
        raise RuntimeError("image %s is %s %s" % (rel_path, img.source, img.filepath))
    return img


def add_udim(rel_path, tiles):
    """A ``TILED`` image at ``rel_path`` (with ``<UDIM>``) holding ``tiles`` (numbers)."""
    img = add_image(rel_path, "TILED")
    for number in tiles:
        if img.tiles.get(number) is None:
            img.tiles.new(tile_number=number)
    got = sorted(t.number for t in img.tiles)
    if got != sorted(tiles):
        raise RuntimeError("UDIM image %s has tiles %r" % (rel_path, got))
    return img


def emission_material(name, images):
    """A material whose output is the emission of the first image; the others hang beside it."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    emit = nodes.new("ShaderNodeEmission")
    links.new(emit.outputs["Emission"], out.inputs["Surface"])
    for i, img in enumerate(images):
        tex = nodes.new("ShaderNodeTexImage")
        tex.image = img
        if i == 0:
            links.new(tex.outputs["Color"], emit.inputs["Color"])
    return mat


def add_quad(scene, name, material, x_range=(-1.0, 1.0), z=0.0):
    """A quad facing +Z from ``x_range`` across, y -1 to 1, with ``material`` and one-tile UVs."""
    mesh = bpy.data.meshes.new(name)
    x0, x1 = x_range
    mesh.from_pydata([(x0, -1, z), (x1, -1, z), (x1, 1, z), (x0, 1, z)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, co in zip(uv.data, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop.uv = co
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def top_camera(scene, name, height=3.0, ortho_scale=2.0):
    """An orthographic camera looking down at the origin; it becomes the scene camera."""
    cam = bpy.data.cameras.new(name)
    cam.type = "ORTHO"
    cam.ortho_scale = ortho_scale
    obj = bpy.data.objects.new(name, cam)
    obj.location = (0.0, 0.0, height)
    scene.collection.objects.link(obj)
    scene.camera = obj
    return obj


def small_cycles(scene, frames=(1, 2), size=32):
    """Cycles on the CPU, 1 sample, ``size`` x ``size``, no denoising: a few-second render."""
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.frame_start, scene.frame_end = frames
    scene.frame_current = frames[0]
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"  # an emission of 1, 0, 0 renders as pure red
    scene.render.filepath = "//render/frame_####"


def link_object(scene, lib_abs, lib_rel, name):
    """Link object ``name`` from the library at ``lib_abs``; store it as ``lib_rel`` (``//``).

    Call it while the file is still unsaved. Blender 4.2 writes the library's
    absolute path (``filepath_abs``) into the file, computed from the saved
    file's path; with no saved path it stays the ``//`` path. The 1000
    underscores overwrite the absolute path left after the NUL of the name.
    """
    if bpy.data.filepath:
        raise RuntimeError("link_object needs an unsaved file")
    with bpy.data.libraries.load(str(lib_abs), link=True, relative=False) as (_src, dst):
        dst.objects = [name]
    if not dst.objects or dst.objects[0] is None:
        raise RuntimeError("could not link %s from %s" % (name, lib_abs))
    lib = dst.objects[0].library
    lib.filepath = "//" + "_" * 1000
    lib.filepath = lib_rel
    scene.collection.objects.link(dst.objects[0])
    return dst.objects[0]


def disk_point_cache(scene, name, frames=(1, 2)):
    """A particle emitter whose point cache is baked to ``//blendcache_<file>/``.

    The file must be saved first: a disk cache needs the ``.blend``'s folder.
    """
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, -1), (0.1, 0, -1), (0, 0.1, -1)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.modifiers.new("Particles", "PARTICLE_SYSTEM")
    psys = obj.particle_systems[0]
    psys.settings.count = 4
    psys.settings.frame_start, psys.settings.frame_end = frames
    psys.settings.render_type = "NONE"
    cache = psys.point_cache
    cache.use_disk_cache = True
    cache.frame_start, cache.frame_end = frames
    with bpy.context.temp_override(scene=scene, point_cache=cache):
        bpy.ops.ptcache.bake_all(bake=True)
    folder = Path(bpy.path.abspath("//blendcache_%s" % Path(bpy.data.filepath).stem))
    files = sorted(p.name for p in folder.glob("*.bphys")) if folder.is_dir() else []
    if not cache.is_baked or not files:
        raise RuntimeError("the point cache was not baked to %s" % folder)
    return obj, folder


def file_output_node(scene, base_path):
    """A compositor File Output node writing to ``base_path`` (4.x scene node tree)."""
    scene.use_nodes = True
    tree = scene.node_tree
    node = tree.nodes.new("CompositorNodeOutputFile")
    node.base_path = base_path
    return node
