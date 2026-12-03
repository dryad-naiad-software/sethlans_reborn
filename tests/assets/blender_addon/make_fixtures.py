# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the Blender add-on fixtures in this folder (Blender add-on spec, chunk 0).

Run it once with Blender 4.2 (``packable``, ``mixed``) and once with Blender
4.5 (``brush45``); see ``README.md`` here for the command and what each file
holds. The privacy check of the scene fixtures (``../scenes/fixture_privacy.py``)
runs on every file written.
"""

import shutil
import sys
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # fixture_scene.py beside this script
sys.path.insert(0, str(HERE.parent / "scenes"))  # fixture_common.py, fixture_privacy.py

import fixture_privacy as PRIVACY  # noqa: E402
from fixture_common import reset, write_png  # noqa: E402
from fixture_scene import (  # noqa: E402
    add_image, add_quad, add_udim, disk_point_cache, emission_material, file_output_node, link_object,
    small_cycles, top_camera,
)

SERIES = tuple(bpy.app.version[:2])
RED, WOOD = (1, 0, 0, 1), (0, 0, 1, 1)  # the linked library's texture is blue, so a render tells them apart


def save(path, compress=True):
    """Save to ``path`` (zstd; remap off: every path is already ``//``) and run the privacy check."""
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=compress, relative_remap=False)
    print("\n".join(PRIVACY.check_file(path)))


def check_tree(folder):
    """Run the privacy check on every companion file under ``folder``."""
    for file in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix in (".png", ".bphys")):
        print(PRIVACY.check_bytes(file.relative_to(folder).as_posix(), file.read_bytes()))


def make_textures(out):
    """``tex/red.png``, the sequence ``seq/f_0001..0003.png``, UDIM tiles 1001 and 1002, ``lib/wood.png``."""
    write_png(out / "tex" / "red.png", RED)
    for frame in (1, 2, 3):
        write_png(out / "seq" / ("f_%04d.png" % frame), (0, frame / 3, 0, 1))
    for tile in (1001, 1002):
        write_png(out / "udim" / ("c.%d.png" % tile), (1, 1, 0, 1))
    write_png(out / "lib" / "wood.png", WOOD)


def make_packable(out):
    """A red plane (``//tex/red.png``) filling an orthographic camera; Cycles CPU, frames 1-2."""
    scene = reset()
    save(out / "packable.blend")
    small_cycles(scene)
    top_camera(scene, "Camera")
    red = add_image("//tex/red.png", "FILE", fake_user=False)
    add_quad(scene, "Plane", emission_material("Red", [red]))
    save(out / "packable.blend")


def make_library(out):
    """``lib/props.blend``: object ``Prop``, the right half of the view, emitting ``//wood.png``."""
    scene = reset()
    save(out / "lib" / "props.blend")
    wood = add_image("//wood.png", "FILE", fake_user=False)
    add_quad(scene, "Prop", emission_material("Wood", [wood]), x_range=(0.0, 1.0), z=0.01)
    save(out / "lib" / "props.blend")


def make_mixed(out):
    """Every kind the pre-flight sorts: see ``README.md``."""
    make_library(out)
    scene = reset()
    scene.name = "Main"
    link_object(scene, out / "lib" / "props.blend", "//lib/props.blend", "Prop")  # before the first save
    save(out / "mixed.blend")
    shutil.rmtree(out / "blendcache_mixed", ignore_errors=True)
    small_cycles(scene)
    scene.cycles.shading_system = True  # Open Shading Language
    top_camera(scene, "Camera")
    red = add_image("//tex/red.png", "FILE", fake_user=False)
    missing = add_image("//tex/missing.png", "FILE", fake_user=False)
    add_quad(scene, "Plane", emission_material("Red", [red, missing]), x_range=(-1.0, 0.0))
    add_image("//seq/f_0001.png", "SEQUENCE")
    add_udim("//udim/c.<UDIM>.png", (1001, 1002))
    disk_point_cache(scene, "Emitter")
    file_output_node(scene, "//fileout/")
    bpy.data.scenes.new("NoCam")  # a second scene without a camera; the window keeps "Main"
    save(out / "mixed.blend")
    check_tree(out)


def make_brush45(out):
    """A mesh in Sculpt Mode with the essentials ``Draw`` brush active, saved in Sculpt Mode.

    Blender stores only a weak reference to the brush asset; opening the file
    links the brush from the opening Blender's own ``datafiles/assets``.
    """
    scene = reset()
    mesh = bpy.data.meshes.new("Sculpt")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new("Sculpt", mesh)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    win = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=win, active_object=obj, object=obj):
        bpy.ops.object.mode_set(mode="SCULPT")
        bpy.ops.brush.asset_activate(asset_library_type="ESSENTIALS",
                                     relative_asset_identifier="brushes/essentials_brushes-mesh_sculpt.blend/Brush/Draw")
    if not any(lib.filepath.endswith("essentials_brushes-mesh_sculpt.blend") for lib in bpy.data.libraries):
        raise RuntimeError("the Draw brush asset was not linked")
    save(out / "brush45.blend")


BUILDERS = {
    (4, 2): {"packable": make_packable, "mixed": make_mixed},
    (4, 5): {"brush45": make_brush45},
}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    out = (Path(argv[argv.index("--out") + 1]) if "--out" in argv else HERE).resolve()
    PRIVACY.configure(out)
    if SERIES not in BUILDERS:
        raise SystemExit("make_fixtures.py needs Blender 4.2 or 4.5, not %s" % bpy.app.version_string)
    builders = BUILDERS[SERIES]
    only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else list(builders)
    unknown = [name for name in only if name not in builders]
    if unknown:
        raise SystemExit("unknown fixtures for Blender %d.%d: %s" % (*SERIES, ", ".join(unknown)))
    if SERIES == (4, 2):
        make_textures(out)
    for name in only:
        builders[name](out)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for leftover in out.rglob("*.blend1"):
        leftover.unlink()


main()
