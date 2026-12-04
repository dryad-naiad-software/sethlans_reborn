# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe step ``pack``: the packing child of BA-PK-1, with everything recorded (chunk 0, items 4, 5, 16).

The host starts it with BA-PK-1's argv, on a scratch copy of a fixture::

    blender --background --factory-startup --disable-autoexec --offline-mode <copy.blend>
            --python-exit-code 3 --python probe_pack.py -- <out.blend> <report.json> <user folder>

It records the referenced files and ``blend_paths`` before packing, after
``pack_all`` and after ``pack_libraries`` (each step's ``RuntimeError`` kept),
then saves the packed copy as BA-PK-1 step 4 does.
"""

import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))

import inventory  # noqa: E402


def snapshot():
    return {"files": inventory.files(), "paths": inventory.paths(), "disk_caches": inventory.disk_caches()}


def run_op(op):
    try:
        return {"result": sorted(op()), "error": None}
    except RuntimeError as exc:
        return {"result": None, "error": str(exc).strip()[:1024]}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    out_blend, report_path = argv[0], Path(argv[1])
    report = {
        "blender": bpy.app.version_string,
        "scene": bpy.context.scene.name,
        "resource_roots": inventory.resource_roots(),
        "disk_caches": inventory.disk_caches(),
        "before": snapshot(),
    }
    report["pack_all"] = run_op(bpy.ops.file.pack_all)
    report["after_pack_all"] = snapshot()
    report["pack_libraries"] = run_op(bpy.ops.file.pack_libraries)
    report["after_pack_libraries"] = snapshot()
    bpy.ops.wm.save_as_mainfile(filepath=out_blend, copy=True, compress=True, relative_remap=False)
    report["saved"] = Path(out_blend).is_file()
    report_path.write_text(json.dumps(report, indent=1), encoding="utf-8")


main()
