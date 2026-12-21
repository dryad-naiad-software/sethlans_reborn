# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Build the scenes of the scene guard test (UR-SC-4).

Runs inside Blender (``--background --factory-startup --python-exit-code 1
--python <this> -- <work folder> <outside folder>``). Each case is a folder
``<work>/<case>/`` holding ``scene.blend`` (a 32x32 Cycles scene, one sample,
one plane); ``<outside>`` holds the files the scenes name from outside the
work copy (``outside.png`` and ``lib.blend``, made here first):

* ``default``: Blender's own startup scene plus a text object (a built-in font)
  and an empty material slot;
* ``clean``: an image of ``//tex.png`` (inside), a File Output node whose slot
  is a plain name and a packed image whose recorded path is outside;
* ``image``: an image whose path is ``<outside>/outside.png``;
* ``climb``: an image whose path is ``//../outside.png`` (climbs out);
* ``library``: a library linked from ``<outside>/lib.blend``;
* ``nested``: a library inside the work copy (``lib_a.blend``) that itself
  links ``<outside>/lib.blend``, so the second library is indirect;
* ``renamed``: like ``nested`` but the inside library is ``lib_a.dat``;
* ``import_eval``: an Import OBJ node of ``<outside>/x.obj`` used by a Geometry
  Nodes modifier, which Blender would read when it evaluates the scene;
* ``import``: an Import OBJ node holding ``<outside>/x.obj``;
* ``import_linked``: an Import OBJ node whose path comes from a String node;
* ``file_output``: a File Output node with an outside folder (redirected);
* ``file_output_slot``: a File Output node whose slot name climbs (``../../x``).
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


def image(path, name="Img"):
    block = bpy.data.images.new(name, 4, 4)
    block.filepath = path
    block.source = "FILE"
    block.use_fake_user = True  # an unused datablock is not saved
    return block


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
        node.directory = folder
        node.file_name = slot
        node.file_output_items.new("RGBA", "Image")
    tree.links.new(tree.nodes.new("CompositorNodeRLayers").outputs["Image"], node.inputs[0])  # it must receive an image
    return node


def import_node(scene_path):
    tree = bpy.data.node_groups.new("Imp", "GeometryNodeTree")
    tree.use_fake_user = True
    node = tree.nodes.new("GeometryNodeImportOBJ")
    node.inputs["Path"].default_value = scene_path
    return tree, node


def relative_save(path):
    bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=False)
    bpy.ops.file.make_paths_relative()
    bpy.ops.wm.save_mainfile()


def default_scene():
    """The startup scene (cube, camera, light) with a text object and an empty material slot."""
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 32
    scene.render.resolution_percentage = 100
    bpy.ops.object.text_add()
    bpy.context.object.data.materials.append(None)
    save("default")


def import_eval():
    scene = reset()
    tree, node = import_node(str(OUTSIDE / "x.obj"))
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    out = tree.nodes.new("NodeGroupOutput")
    tree.links.new(node.outputs[0], out.inputs[0])
    plane = bpy.context.object
    plane.modifiers.new("GN", "NODES").node_group = tree
    scene.frame_current = 1
    save("import_eval")


def nested():
    reset()
    with bpy.data.libraries.load(str(OUTSIDE / "lib.blend"), link=True, relative=False) as (src, dst):
        dst.materials = list(src.materials)
    bpy.context.object.name = "ObjA"
    bpy.context.object.data.materials.append(dst.materials[0])
    (WORK / "nested").mkdir(parents=True, exist_ok=True)
    relative_save(WORK / "nested" / "lib_a.blend")
    reset()
    with bpy.data.libraries.load(str(WORK / "nested" / "lib_a.blend"), link=True, relative=False) as (src, dst):
        dst.objects = ["ObjA"]
    bpy.context.scene.collection.objects.link(dst.objects[0])
    relative_save(WORK / "nested" / "scene.blend")
    print("NESTED LIBRARIES", [(lib.name, lib.filepath) for lib in bpy.data.libraries])


def renamed():
    """Like ``nested``, but the library inside the work copy is ``lib_a.dat``: Blender loads it by content."""
    reset()
    with bpy.data.libraries.load(str(OUTSIDE / "lib.blend"), link=True, relative=False) as (src, dst):
        dst.materials = list(src.materials)
    bpy.context.object.name = "ObjA"
    bpy.context.object.data.materials.append(dst.materials[0])
    (WORK / "renamed").mkdir(parents=True, exist_ok=True)
    relative_save(WORK / "renamed" / "lib_a.dat")
    reset()
    with bpy.data.libraries.load(str(WORK / "renamed" / "lib_a.dat"), link=True, relative=False) as (src, dst):
        dst.objects = ["ObjA"]
    bpy.context.scene.collection.objects.link(dst.objects[0])
    relative_save(WORK / "renamed" / "scene.blend")


def build():
    OUTSIDE.mkdir(parents=True, exist_ok=True)
    default_scene()
    reset()
    bpy.data.materials.new("FromLib")
    bpy.data.libraries.write(str(OUTSIDE / "lib.blend"), {bpy.data.materials[0]})
    bpy.data.images.new("Out", 4, 4).save(filepath=str(OUTSIDE / "outside.png"))
    out_png = str(OUTSIDE / "outside.png")

    scene = reset()
    image("//tex.png")
    packed = bpy.data.images.new("Packed", 4, 4)
    packed.filepath = out_png
    packed.use_fake_user = True
    packed.pack()
    file_output(scene, "//renders/", "plain_name")
    save("clean")

    reset()
    image(out_png)
    save("image")

    reset()
    image("//../outside.png")
    save("climb")

    reset()
    with bpy.data.libraries.load(str(OUTSIDE / "lib.blend"), link=True, relative=False) as (src, dst):
        dst.materials = list(src.materials)
    bpy.context.object.data.materials.append(dst.materials[0])  # a library is saved only while used
    save("library")

    if hasattr(bpy.types, "GeometryNodeImportOBJ"):  # Blender 4.4 and later
        reset()
        import_node(str(OUTSIDE / "x.obj"))
        save("import")

        reset()
        tree, node = import_node("")
        text = tree.nodes.new("FunctionNodeInputString")
        tree.links.new(text.outputs[0], node.inputs["Path"])
        save("import_linked")

    nested()
    renamed()
    if hasattr(bpy.types, "GeometryNodeImportOBJ"):
        import_eval()

    scene = reset()
    file_output(scene, str(OUTSIDE) + "/", "frame")
    save("file_output")

    scene = reset()
    file_output(scene, "//renders/", "../../escape")
    save("file_output_slot")


build()
print("GUARD SCENES BUILT")
