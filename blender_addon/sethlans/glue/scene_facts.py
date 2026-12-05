# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene facts: ``bpy`` read on the main thread into a ``SceneFacts`` (BA-PF-1, BA-PF-4).

``read(context)`` is called at Check and at Send; the core's pre-flight and
the send task get only the plain values.  Version difference (verified on
Blender 4.2.23, 4.5.17 and 5.3.0 by ``tests/blender_addon/in_blender/case_facts.py``):
the compositor tree is ``Scene.node_tree`` on 4.x and
``Scene.compositing_node_group`` on 5.x.

The OptiX denoiser (PF-W10): ``cycles.denoiser``'s items are built at run
time from the devices Cycles sees, so on a computer without an OptiX device
a stored OptiX reads back as ``''``; its stored value (``2``) stays.  The
denoiser is read only when Cycles denoises, so Cycles is not asked for its
devices otherwise.
"""

from ..core.facts import SceneFacts
from . import scene_files

OPTIX_STORED = 2  # the stored value of cycles.denoiser for OptiX (OpenImageDenoise is 4)
FILE_OUTPUT_NODE = 'CompositorNodeOutputFile'
COMPOSITING_GROUP_VERSION = (5, 0, 0)


def denoiser(cycles):
    """``'OPTIX'`` when the scene stores the OptiX denoiser, else ``cycles.denoiser``."""
    if cycles.get('denoiser') == OPTIX_STORED or cycles.denoiser == 'OPTIX':
        return 'OPTIX'
    return cycles.denoiser


def compositor_tree(scene, version):
    """The scene's compositor node tree (``None`` when it has none)."""
    if tuple(version[:3]) >= COMPOSITING_GROUP_VERSION:
        return scene.compositing_node_group
    return scene.node_tree


def has_file_output(tree, seen=None):
    """``True`` when ``tree`` or a node group in it holds a File Output node (PF-W5)."""
    if tree is None:
        return False
    seen = set() if seen is None else seen
    key = tree.as_pointer()  # not the name: a linked group may share a local one's name
    if key in seen:
        return False
    seen.add(key)
    for node in tree.nodes:
        if node.bl_idname == FILE_OUTPUT_NODE:
            return True
        if node.type == 'GROUP' and has_file_output(node.node_tree, seen):
            return True
    return False


def _cycles_facts(scene):
    """``(cycles device, uses OSL, denoising, denoiser)``; empty for other engines."""
    if scene.render.engine != 'CYCLES':
        return '', False, False, ''
    cycles = scene.cycles
    denoising = bool(cycles.use_denoising)
    return cycles.device, bool(cycles.shading_system), denoising, denoiser(cycles) if denoising else ''


def resource_roots(bpy):
    """Blender's own ``LOCAL`` and ``SYSTEM`` folders (``tidy`` skips an empty one)."""
    return (bpy.utils.resource_path('LOCAL'), bpy.utils.resource_path('SYSTEM'))


def read(context):
    """The ``SceneFacts`` of the open file and ``context.scene``."""
    import bpy

    scene = context.scene
    settings = scene.render.image_settings
    version = tuple(bpy.app.version)
    device, osl, denoising, chosen = _cycles_facts(scene)
    missing, unpackable, packable = scene_files.file_lists(bpy.data, bpy.path.abspath, version,
                                                           resource_roots(bpy))
    return SceneFacts(
        online_access=bool(bpy.app.online_access),
        is_saved=bool(bpy.data.is_saved),
        is_dirty=bool(bpy.data.is_dirty),
        filepath=bpy.data.filepath,
        scene_name=scene.name,
        engine=scene.render.engine,
        frame_current=scene.frame_current,
        frame_start=scene.frame_start,
        frame_end=scene.frame_end,
        frame_step=scene.frame_step,
        has_camera=scene.camera is not None,
        file_format=settings.file_format,
        jpeg_quality=settings.quality,
        color_depth=settings.color_depth,
        cycles_device=device,
        uses_osl=osl,
        use_denoising=denoising,
        denoiser=chosen,
        has_file_output_node=has_file_output(compositor_tree(scene, version)),
        blender_version=version,
        missing_files=missing,
        unpackable=unpackable,
        packable_files=packable,
    )
