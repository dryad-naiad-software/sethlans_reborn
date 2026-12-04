# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers of ``make_fixtures.py`` (Blender scenes spec, chunks 0 and 1b).

They run in Blender's Python: start an empty file, read the SC-RD-6 values
from ``bpy``, save with the privacy check, and write the JSON, PNG and zip
files the fixtures come with.
"""

import json
import zipfile

import bpy
import fixture_privacy as PRIVACY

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
    # The factory startup's sequencer keeps a last image folder, //../../../../Desktop/, that
    # Python cannot reach (Editing.act_imagedir): replace it with a new, empty sequencer.
    win.scene.sequence_editor_clear()
    win.scene.sequence_editor_create()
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


def write_zip(stage, path):
    """Zip ``stage`` with fixed times and sorted names, so reruns match."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(p for p in stage.rglob("*") if p.is_file() and p.suffix != ".blend1"):
            info = zipfile.ZipInfo(file.relative_to(stage).as_posix(), ZIP_TIME)
            info.external_attr = 0o644 << 16
            zf.writestr(info, file.read_bytes(), zipfile.ZIP_DEFLATED)
