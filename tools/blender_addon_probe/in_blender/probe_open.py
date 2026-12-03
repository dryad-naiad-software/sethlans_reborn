# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe step ``open``: a packed copy opened on its own, as a worker would (chunk 0, items 4, 18).

The host copies the packed ``.blend`` alone into an empty folder, so no file
it named can be found beside it, and runs::

    blender --background --factory-startup --disable-autoexec <copy.blend>
            --python-exit-code 3 --python probe_open.py -- <result.json> <render.png> [<x>,<y> ...] [--gpu-eevee]

It records what is packed and still referenced, renders the active scene's
current frame on the CPU (the fixtures are 32 x 32, 1 sample) and reads the
pixel at each ``x,y``: red is the packed ``tex/red.png``, blue the linked
library's packed ``wood.png``. It also lists every scene's engine as this
Blender reads it, and each Geometry Nodes object's evaluated vertex count
(a packed bake gives the baked count, a missing one the live count).
``--gpu-eevee`` also renders an Eevee scene (with the active camera linked
in); that render uses the GPU, so the probe passes it only when asked.
"""

import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))

import inventory  # noqa: E402


def render(path, points):
    """Render to ``path`` and return the RGB (0-255) at each point, or the error."""
    scene = bpy.context.scene
    if scene.camera is None:
        return {"error": "no camera"}
    if scene.render.engine == "CYCLES":
        scene.cycles.device = "CPU"
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(path)
    try:
        bpy.ops.render.render(write_still=True)
    except RuntimeError as exc:
        return {"error": str(exc)[:500]}
    return read_pixels(path, points)


def read_pixels(path, points):
    """``{"size", "pixels": {"x,y": [r, g, b] (0-255)}}`` of a rendered PNG."""
    img = bpy.data.images.load(str(path))
    width, height = img.size
    px = img.pixels[:]
    out = {}
    for point in points:
        x, y = (int(v) for v in point.split(","))
        i = (y * width + x) * 4
        out[point] = [round(c * 255) for c in px[i:i + 3]]
    return {"size": [width, height], "pixels": out}


def scenes():
    return [{"name": s.name, "engine": s.render.engine, "camera": s.camera is not None} for s in bpy.data.scenes]


def gn_vertices():
    """``{object: evaluated vertex count}`` for every object with a Geometry Nodes modifier."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    out = {}
    for obj in bpy.data.objects:
        if obj.type == "MESH" and any(m.type == "NODES" for m in obj.modifiers):
            out[obj.name] = len(obj.evaluated_get(depsgraph).data.vertices)
    return out


def eevee_render(path, points):
    """Render the first non-Cycles scene other than the active one, with the active camera linked in."""
    active = bpy.context.scene
    other = next((s for s in bpy.data.scenes if s != active and s.render.engine != "CYCLES"), None)
    if other is None or active.camera is None:
        return {"error": "no Eevee scene or no camera"}
    if active.camera.name not in other.collection.objects:
        other.collection.objects.link(active.camera)
    other.camera = active.camera
    for obj in [o for o in active.collection.objects if o.type == "MESH"]:
        if obj.name not in other.collection.objects:
            other.collection.objects.link(obj)
    other.render.resolution_x, other.render.resolution_y = active.render.resolution_x, active.render.resolution_y
    other.render.image_settings.file_format = "PNG"
    other.render.filepath = str(path)
    result = {"scene": other.name, "engine_before": other.render.engine}
    try:
        bpy.ops.render.render(write_still=True, scene=other.name)
    except RuntimeError as exc:
        result["error"] = str(exc)[:500]
        return result
    result.update(read_pixels(path, points))
    return result


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    gpu_eevee = "--gpu-eevee" in argv
    points = [a for a in argv[2:] if a != "--gpu-eevee"]
    result = {
        "blender": bpy.app.version_string,
        "file_version": list(bpy.data.version),
        "scene": bpy.context.scene.name,
        "engine": bpy.context.scene.render.engine,
        "files": inventory.files(),
        "paths": inventory.paths(),
        "objects": sorted((o.name, o.library.name if o.library else None) for o in bpy.data.objects),
        "scenes": scenes(),
        "gn_vertices": gn_vertices(),
        "render": render(Path(argv[1]), points),
    }
    result["eevee_render"] = (eevee_render(Path(argv[1]).with_name("eevee.png"), points) if gpu_eevee
                              else {"skipped": "GPU render not asked for (CPU only)"})
    Path(argv[0]).write_text(json.dumps(result, indent=1), encoding="utf-8")


main()
