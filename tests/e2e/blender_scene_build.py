# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Build the textured scene of the Blender scenes e2e tests (spec test 28, AC-1, AC-2).

Runs inside Blender (``--background --factory-startup --python-exit-code 1
--python <this> -- <out folder>``). ``<out>/textures/red.png`` must exist;
the script writes ``<out>/scene.blend``: one plane filling an orthographic
camera's view, its material an Emission shader fed by an Image Texture that
uses ``//textures/red.png`` (relative, not packed). The view transform is
Standard, so the texture's red reaches the PNG unchanged, and a missing
texture shows as Cycles' magenta.

The scene carries AC-2's values: Cycles, 4096 samples, 3840x2160 at 50 %,
frames 0-120 with frame 0 current. Adaptive sampling (on) and a 10 s time
limit keep the CPU render short: the flat emission converges at once.
Denoising is off. Every value is read back; a mismatch or a missing
``bpy`` name stops the script with exit code 1.
"""

import sys
from pathlib import Path

import bpy

TEXTURE = "//textures/red.png"
VALUES = {
    "render.engine": "CYCLES",
    "cycles.samples": 4096,
    "cycles.use_adaptive_sampling": True,
    "cycles.use_denoising": False,
    "cycles.time_limit": 10.0,
    "render.resolution_x": 3840,
    "render.resolution_y": 2160,
    "render.resolution_percentage": 50,
    "frame_start": 0,
    "frame_end": 120,
    "frame_current": 0,
    "view_settings.view_transform": "Standard",
}


def _owner(scene, dotted):
    *path, attr = dotted.split(".")
    owner = scene
    for part in path:
        owner = getattr(owner, part)
    return owner, attr


def set_values(scene):
    """Set ``VALUES`` on ``scene`` and read each one back."""
    for dotted, value in VALUES.items():
        owner, attr = _owner(scene, dotted)
        setattr(owner, attr, value)
    for dotted, value in VALUES.items():
        owner, attr = _owner(scene, dotted)
        if getattr(owner, attr) != value:
            raise RuntimeError("%s is %r, not %r" % (dotted, getattr(owner, attr), value))


def add_plane(scene, material):
    """A 4 x 4 plane at the origin, facing +Z, with a UV map and ``material``."""
    mesh = bpy.data.meshes.new("PlaneMesh")
    mesh.from_pydata([(-2, -2, 0), (2, -2, 0), (2, 2, 0), (-2, 2, 0)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, corner in zip(mesh.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
        uv.data[loop.index].uv = corner
    mesh.materials.append(material)
    obj = bpy.data.objects.new("Plane", mesh)
    scene.collection.objects.link(obj)


def add_camera(scene):
    """An orthographic camera 5 units above the plane, looking down; its 2-unit view lies inside the plane."""
    cam = bpy.data.cameras.new("Cam")
    cam.type = "ORTHO"
    cam.ortho_scale = 2.0
    obj = bpy.data.objects.new("Cam", cam)
    obj.location = (0.0, 0.0, 5.0)
    scene.collection.objects.link(obj)
    scene.camera = obj


def red_material():
    """Image Texture (``TEXTURE``) -> Emission -> Material Output."""
    image = bpy.data.images.load(TEXTURE)
    image.filepath = TEXTURE
    if image.filepath != TEXTURE or image.packed_file is not None:
        raise RuntimeError("the texture is %r, packed %s" % (image.filepath, image.packed_file is not None))
    mat = bpy.data.materials.new("Red")
    if mat.node_tree is None:
        mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Strength"].default_value = 1.0
    output = nodes.new("ShaderNodeOutputMaterial")
    links.new(tex.outputs["Color"], emission.inputs["Color"])
    links.new(emission.outputs["Emission"], output.inputs["Surface"])
    return mat


def main():
    out = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    if not (out / "textures" / "red.png").is_file():
        raise RuntimeError("missing %s" % (out / "textures" / "red.png"))
    blend = str(out / "scene.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=blend)  # so "//" means <out>
    scene = bpy.context.scene
    set_values(scene)
    add_plane(scene, red_material())
    add_camera(scene)
    bpy.ops.wm.save_as_mainfile(filepath=blend, relative_remap=True, compress=False)
    print("SCENE BUILT:", bpy.app.version_string)


main()
