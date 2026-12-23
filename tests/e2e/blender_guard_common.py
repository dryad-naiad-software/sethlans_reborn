# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Helpers of the scripts that build the scene guard test's scenes; they run inside Blender.

The command line is the build script's: ``-- <work folder> <outside folder>``.
"""

import sys
from pathlib import Path

import bpy

ARGS = sys.argv[sys.argv.index("--") + 1:]
WORK, OUTSIDE = Path(ARGS[0]), Path(ARGS[1])


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 32
    scene.render.resolution_percentage = 100
    scene.frame_current = scene.frame_start = scene.frame_end = 1
    bpy.ops.mesh.primitive_plane_add()
    camera = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
    scene.collection.objects.link(camera)
    camera.location = (0, 0, 5)
    scene.camera = camera
    return scene


def save(case):
    folder = WORK / case
    folder.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "scene.blend"), relative_remap=False)


def compositor(scene):
    """The scene's compositor node tree (4.x ``node_tree``; 5.x a node group)."""
    if bpy.app.version >= (5, 0, 0):
        scene.compositing_node_group = bpy.data.node_groups.new("Comp", "CompositorNodeTree")
        return scene.compositing_node_group
    scene.use_nodes = True
    return scene.node_tree


def file_output(scene, folder, slot):
    tree = compositor(scene)
    node = tree.nodes.new("CompositorNodeOutputFile")
    if hasattr(node, "base_path"):  # 4.x
        node.base_path = folder
        node.file_slots[0].path = slot
    else:  # 5.x
        node.format.media_type = "IMAGE"  # the default is a multilayer EXR
        node.format.file_format = "PNG"
        node.directory = folder
        node.file_name = slot
        node.file_output_items.new("RGBA", "Image")
    tree.links.new(tree.nodes.new("CompositorNodeRLayers").outputs["Image"], node.inputs[0])  # it must receive an image
    return node


def relative_save(path):
    bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=False)
    bpy.ops.file.make_paths_relative()
    bpy.ops.wm.save_mainfile()
