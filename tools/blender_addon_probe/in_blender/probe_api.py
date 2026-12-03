# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe step ``api`` (Blender add-on spec, chunk 0, items 1, 2, 3, 9, 11, 12).

Run in ``--background --factory-startup``::

    blender ... --python probe_api.py -- <result.json> [<tls port> <tls sha256>]

It writes one JSON object: Python and ``ssl`` facts, the pinned request to
the local TLS server (when a port is given), every name of the spec's
Verified table, the multilayer EXR mapping, operator memory of a
``SKIP_SAVE`` property, and whether ``bpy.app.binary_path`` starts a child.
"""

import json
import subprocess
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))

import names  # noqa: E402
import tls_check  # noqa: E402


def image_formats():
    """What ``file_format`` reads after choosing multilayer EXR and video (item 3)."""
    settings = bpy.context.scene.render.image_settings
    has_media = "media_type" in settings.bl_rna.properties
    out = {"media_type_present": has_media}
    for media, fmt in (("MULTI_LAYER_IMAGE", "OPEN_EXR_MULTILAYER"), ("VIDEO", "FFMPEG"), ("IMAGE", "PNG")):
        try:
            if has_media:
                settings.media_type = media
                out[media] = {"file_format": settings.file_format}
            settings.file_format = fmt
            out.setdefault(media, {})["set_" + fmt] = settings.file_format
        except (TypeError, ValueError) as exc:
            out.setdefault(media, {})["error"] = str(exc)
    return out


SKIP_SAVE = {"SKIP_SAVE"}  # outside the annotation: pyflakes reads strings there as names


class SKIPPROBE_OT_code(bpy.types.Operator):
    """Stands for the pairing dialog's operator (BA-NET-5)."""

    bl_idname = "sethlans_probe.code"
    bl_label = "Probe code"
    bl_options = {"REGISTER"}

    code: bpy.props.StringProperty(options=SKIP_SAVE)
    plain: bpy.props.StringProperty()

    def execute(self, context):
        SEEN.append({"code": self.code, "plain": self.plain})
        return {"FINISHED"}


SEEN = []


def _two_calls(undo):
    """Call the operator twice: first with both properties set, then with none.

    With ``undo=True`` a ``bpy.ops`` call takes the path a UI call takes and
    uses operator memory; with ``undo=False`` (a plain script call) it does not.
    """
    SEEN.clear()
    bpy.ops.sethlans_probe.code("EXEC_DEFAULT", undo, code="SECRET", plain="KEEP")
    bpy.ops.sethlans_probe.code("EXEC_DEFAULT", undo)
    wm = bpy.context.window_manager
    last = wm.operator_properties_last("sethlans_probe.code")
    history = [{"code": op.properties.code, "plain": op.properties.plain}
               for op in wm.operators if op.bl_idname == "SETHLANS_PROBE_OT_code"]
    return {"second_call_saw": SEEN[1] if len(SEEN) > 1 else None,
            "last_properties": {"code": getattr(last, "code", None), "plain": getattr(last, "plain", None)},
            "operator_history": history}


def skip_save():
    """Operator memory of a ``SKIP_SAVE`` property (item 12): script calls and UI-path calls."""
    bpy.utils.register_class(SKIPPROBE_OT_code)
    try:
        return {"script_call": _two_calls(False), "ui_path_call": _two_calls(True)}
    finally:
        bpy.utils.unregister_class(SKIPPROBE_OT_code)


def child_start():
    """Start ``bpy.app.binary_path`` as a background child (item 9)."""
    argv = [bpy.app.binary_path, "--background", "--factory-startup", "--python-expr",
            "import bpy; print('PROBE_CHILD', bpy.app.version_string)"]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"binary_path": bpy.app.binary_path, "ok": False, "error": str(exc)}
    line = [x for x in done.stdout.splitlines() if x.startswith("PROBE_CHILD")]
    return {"binary_path": bpy.app.binary_path, "exit": done.returncode, "ok": bool(line),
            "line": line[0] if line else done.stdout[-300:]}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    result = {
        "blender": bpy.app.version_string,
        "version": list(bpy.app.version),
        "tls_env": tls_check.environment(),
        "online_access": bpy.app.online_access,
        "resource_path": {k: bpy.utils.resource_path(k) for k in ("USER", "LOCAL", "SYSTEM")},
        "names": names.check_all(),
        "versioned_names": names.check_all(names.VERSIONED),
        "engines": names.engines(),
        "cycles": names.cycles_names(),
        "image_formats": image_formats(),
        "skip_save": skip_save(),
        "child": child_start(),
    }
    if len(argv) >= 3:
        result["tls"] = tls_check.run(int(argv[1]), argv[2])
    Path(argv[0]).write_text(json.dumps(result, indent=1), encoding="utf-8")


main()
