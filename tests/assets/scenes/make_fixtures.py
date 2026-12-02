# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the scene-reader fixtures in this folder (Blender scenes spec, chunk 0).

Run it once with a Blender 4.5 build and once with a Blender 5.0 build; see
``README.md`` here for the command, the fixtures and the JSON they come with.
"""

import importlib.util
import json
import shutil
import sys
import zipfile
from pathlib import Path

import bpy

_SPEC = importlib.util.spec_from_file_location("fixture_privacy", Path(__file__).with_name("fixture_privacy.py"))
PRIVACY = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(PRIVACY)

# FileGlobal.minversion of each series (BLENDER_FILE_MIN_VERSION).
MIN_BLENDER = {(4, 5): "3.6", (5, 0): "4.5"}
ENGINE_CHOICE = {"CYCLES": "CYCLES", "BLENDER_EEVEE": "BLENDER_EEVEE_NEXT",
                 "BLENDER_EEVEE_NEXT": "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH": "WORKBENCH"}
SERIES = tuple(bpy.app.version[:2])
ZIP_TIME = (1980, 1, 1, 0, 0, 0)


def reset():
    """Start an empty file with one workspace and screen (small fixtures)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_negative_frames = True  # else frame -3 is clamped to 0
    win = bpy.context.window_manager.windows[0]
    bpy.data.batch_remove([w for w in bpy.data.workspaces if w != win.workspace])
    bpy.data.batch_remove([s for s in bpy.data.screens if s != win.screen])
    return win.scene


def add_camera(scene, name):
    """Add a camera object to ``scene`` and make it the scene camera."""
    obj = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(obj)
    scene.camera = obj


def cycles_values(scene):
    """``cycles_samples``, ``cycles_feature_set``: None when unset (5.0 has no feature set)."""
    cyc = scene.cycles
    samples = cyc.samples if cyc.is_property_set("samples") else None
    feature_set = None
    if "feature_set" in cyc.bl_rna.properties and cyc.is_property_set("feature_set"):
        feature_set = cyc.feature_set
    return samples, feature_set


def uses_compositor(scene):
    """R_DOCOMP and a compositor tree (5.0 node group, else 4.x scene tree)."""
    if not scene.render.use_compositing:
        return False
    if "compositing_node_group" in scene.bl_rna.properties:
        return scene.compositing_node_group is not None
    return bool(scene.use_nodes and scene.node_tree is not None)


def scene_values():
    """The SC-RD-6 values of the active scene."""
    scene = bpy.context.window_manager.windows[0].scene
    r = scene.render
    samples, feature_set = cycles_values(scene)
    return {
        "scene_name": scene.name,
        "engine": r.engine,
        "engine_choice": ENGINE_CHOICE.get(r.engine),
        "frame_start": scene.frame_start,
        "frame_end": scene.frame_end,
        "frame_current": scene.frame_current,
        "frame_step": scene.frame_step,
        "resolution_x": r.resolution_x,
        "resolution_y": r.resolution_y,
        "resolution_percentage": r.resolution_percentage,
        "fps": r.fps,
        "fps_base": r.fps_base,
        "eevee_samples": scene.eevee.taa_render_samples,
        "cycles_samples": samples,
        "cycles_feature_set": feature_set,
        "camera_name": scene.camera.name if scene.camera else None,
        "uses_compositor": uses_compositor(scene),
        "saved_with": "%d.%d" % SERIES,
        "min_blender": MIN_BLENDER[SERIES],
        "scene_count": len(bpy.data.scenes),
        "scene_names": [s.name for s in bpy.data.scenes],
    }


def save(path, want=None, compress=False, remap=True):
    """Save to ``path``; return its values after checking those in ``want``."""
    values = scene_values()
    wrong = {k: values[k] for k, v in (want or {}).items() if values[k] != v}
    if wrong:
        raise RuntimeError("%s: Blender did not keep %r (wanted %r)" % (path.name, wrong, want))
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=compress, relative_remap=remap)
    print("\n".join(PRIVACY.check_file(path)))
    return values


def write_json(path, entries):
    """Write ``{blend entry: values}`` as the fixture's expected JSON."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(dict(sorted(entries.items())), fh, indent=2)
        fh.write("\n")


def write_png(path, rgba):
    """Write a 4x4 PNG of one colour (``path`` must be absolute)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = bpy.data.images.new(path.stem, 4, 4)
    img.pixels = list(rgba) * 16
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    if not path.is_file():
        raise RuntimeError("Blender did not write %s" % path)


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


def make_s45(out):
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


def write_zip(stage, path):
    """Zip ``stage`` with fixed times and sorted names, so reruns match."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(p for p in stage.rglob("*") if p.is_file() and p.suffix != ".blend1"):
            info = zipfile.ZipInfo(file.relative_to(stage).as_posix(), ZIP_TIME)
            info.external_attr = 0o644 << 16
            zf.writestr(info, file.read_bytes(), zipfile.ZIP_DEFLATED)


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


def make_s50c(out):
    """5.0 plain; Cycles 64 samples."""
    scene = reset()
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 64
    add_camera(scene, "Camera")
    want = {"cycles_samples": 64, "uses_compositor": False}
    write_json(out / "s50c.json", {"s50c.blend": save(out / "s50c.blend", want)})


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    # Absolute: Blender silently writes no image to a relative path.
    out = (Path(argv[argv.index("--out") + 1]) if "--out" in argv else Path(__file__).parent).resolve()
    PRIVACY.configure(out)
    if SERIES not in MIN_BLENDER:
        raise SystemExit("make_fixtures.py needs Blender 4.5 or 5.0, not %s" % bpy.app.version_string)
    tmp = out / "_build"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        if SERIES == (4, 5):
            make_s45(out)
            make_s45p(out, tmp)
        else:
            make_s50z(out, tmp)
            make_s50c(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for leftover in out.glob("*.blend1"):
        leftover.unlink()


main()
