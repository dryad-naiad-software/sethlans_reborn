# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the scene-reader fixtures in this folder (Blender scenes spec, chunks 0 and 1b).

Run it once with a Blender 4.5 build and once with a Blender 5.0 build; see
``README.md`` here for the command, the fixtures and the JSON they come with.
The sequencer fixtures of chunk 1b are built by ``fixture_vse.py``.
"""

import shutil
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the helper modules beside this script

from fixture_common import (  # noqa: E402
    MIN_BLENDER, PRIVACY, SERIES, add_camera, reset, save, write_json, write_png, write_zip,
)
import fixture_vse  # noqa: E402


def add_image(rel_path, source):
    """An image of ``source`` at the ``//`` path ``rel_path``, with a fake user."""
    first = Path(bpy.path.abspath(rel_path.replace("<UDIM>", "1001")))
    if not first.is_file():
        raise RuntimeError("missing image file %s" % first)
    img = bpy.data.images.new(first.name, 4, 4)
    img.source = source
    img.filepath = rel_path
    img.use_fake_user = True
    if (img.source, img.filepath) != (source, rel_path):
        raise RuntimeError("image %s is %s %s" % (rel_path, img.source, img.filepath))
    return img


def build_library(path, image_path, compress=False):
    """A library with an object ``Prop``; its material uses ``image_path``."""
    scene = reset()
    save(path)
    mesh = bpy.data.meshes.new("PropMesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new("Prop", mesh)
    scene.collection.objects.link(obj)
    mat = bpy.data.materials.new("PropMat")
    if mat.node_tree is None:
        mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    if image_path is not None:
        node.image = add_image(image_path, "FILE")
    mesh.materials.append(mat)
    return save(path, compress=compress, remap=False)


def link_prop(scene, lib_path):
    """Link the object ``Prop`` from ``lib_path`` into ``scene``."""
    with bpy.data.libraries.load(lib_path, link=True, relative=True) as (_src, dst):
        dst.objects = ["Prop"]
    if not dst.objects or dst.objects[0] is None:
        raise RuntimeError("could not link Prop from %s" % lib_path)
    lib = dst.objects[0].library
    lib.filepath = "//" + "_" * 1000  # overwrite the absolute path linking leaves after the NUL
    lib.filepath = lib_path
    scene.collection.objects.link(dst.objects[0])


def make_s45(out, _tmp):
    """4.5 plain; two scenes, the second active with the chunk 0 values."""
    reset()
    shot = bpy.data.scenes.new("Shot")
    bpy.context.window_manager.windows[0].scene = shot
    shot.render.engine = "CYCLES"
    shot.cycles.samples = 37
    shot.cycles.feature_set = "EXPERIMENTAL"
    shot.frame_start, shot.frame_end, shot.frame_step = 0, 48, 2
    shot.frame_current = -3
    r = shot.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = 1280, 720, 50
    r.fps, r.fps_base = 30, 1.001
    add_camera(shot, "CamMain")
    want = {"scene_name": "Shot", "cycles_samples": 37, "cycles_feature_set": "EXPERIMENTAL",
            "frame_start": 0, "frame_end": 48, "frame_step": 2, "frame_current": -3,
            "resolution_x": 1280, "resolution_y": 720, "resolution_percentage": 50,
            "camera_name": "CamMain", "scene_names": ["Scene", "Shot"]}
    write_json(out / "s45.json", {"s45.blend": save(out / "s45.blend", want)})


def make_s45p(out, tmp):
    """4.5 plain, with a packed (zstd) library."""
    build_library(tmp / "pack" / "props.blend", None, compress=True)
    scene = reset()
    save(tmp / "pack" / "s45p.blend")
    link_prop(scene, "//props.blend")
    bpy.ops.file.pack_libraries()
    if bpy.data.libraries[0].packed_file is None:
        raise RuntimeError("the library was not packed")
    add_camera(scene, "Cam")
    write_json(out / "s45p.json", {"s45p.blend": save(out / "s45p.blend", remap=False)})


def make_images(stage):
    """The external images of the zip fixture."""
    write_png(stage / "tex" / "red.png", (1, 0, 0, 1))
    for frame in (1, 2, 3):
        write_png(stage / "seq" / ("f_%04d.png" % frame), (0, frame / 3, 0, 1))
    for tile in (1001, 1002):
        write_png(stage / "udim" / ("c.%d.png" % tile), (0, 0, 1, 1))
    write_png(stage / "lib" / "wood.png", (0.5, 0.3, 0.1, 1))


def build_other(path):
    """The zip's second ``.blend``: one Workbench scene."""
    scene = reset()
    scene.name = "Other"
    scene.render.engine = "BLENDER_WORKBENCH"
    add_camera(scene, "OtherCam")
    return save(path, {"scene_name": "Other", "engine_choice": "WORKBENCH"})


def build_s50(stage):
    """5.0 zstd; Eevee 16 samples, Cycles samples never set, compositor on."""
    scene = reset()
    save(stage / "s50.blend")
    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = 16
    scene.render.use_compositing = True
    scene.compositing_node_group = bpy.data.node_groups.new("Compositor", "CompositorNodeTree")
    add_camera(scene, "Camera")
    add_image("//tex/red.png", "FILE")
    add_image("//seq/f_0001.png", "SEQUENCE")
    add_image("//udim/c.<UDIM>.png", "TILED")
    link_prop(scene, "//lib/props.blend")
    want = {"engine_choice": "BLENDER_EEVEE_NEXT", "eevee_samples": 16, "cycles_samples": None,
            "uses_compositor": True}
    return save(stage / "s50.blend", want, compress=True, remap=False)


def make_s50z(out, tmp):
    """``s50.blend``, and the zip that holds it with its external files."""
    stage = tmp / "s50z"
    make_images(stage)
    expected = {"lib/props.blend": build_library(stage / "lib" / "props.blend", "//wood.png")}
    expected["other.blend"] = build_other(stage / "other.blend")
    expected["s50.blend"] = build_s50(stage)
    write_zip(stage, out / "s50z.zip")
    print("\n".join(PRIVACY.check_file(out / "s50z.zip")))
    write_json(out / "s50z.json", expected)
    shutil.copyfile(stage / "s50.blend", out / "s50.blend")
    write_json(out / "s50.json", {"s50.blend": expected["s50.blend"]})


def make_s50c(out, _tmp):
    """5.0 plain; Cycles 64 samples."""
    scene = reset()
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 64
    add_camera(scene, "Camera")
    want = {"cycles_samples": 64, "uses_compositor": False}
    write_json(out / "s50c.json", {"s50c.blend": save(out / "s50c.blend", want)})


# The fixtures each series builds, by name (``--only`` picks some of them).
BUILDERS = {
    (4, 5): {"s45": make_s45, "s45p": make_s45p, "s45v": fixture_vse.make_s45v},
    (5, 0): {"s50z": make_s50z, "s50c": make_s50c, "s50v": fixture_vse.make_s50v},
}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    # Absolute: Blender silently writes no image to a relative path.
    out = (Path(argv[argv.index("--out") + 1]) if "--out" in argv else Path(__file__).parent).resolve()
    PRIVACY.configure(out)
    if SERIES not in MIN_BLENDER:
        raise SystemExit("make_fixtures.py needs Blender 4.5 or 5.0, not %s" % bpy.app.version_string)
    builders = BUILDERS[SERIES]
    only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else list(builders)
    unknown = [name for name in only if name not in builders]
    if unknown:
        raise SystemExit("unknown fixtures for Blender %d.%d: %s" % (*SERIES, ", ".join(unknown)))
    tmp = out / "_build"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        for name in only:
            builders[name](out, tmp)
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)  # close the movie and cache files it holds open
        shutil.rmtree(tmp, ignore_errors=True)
    for leftover in out.glob("*.blend1"):
        leftover.unlink()


main()
