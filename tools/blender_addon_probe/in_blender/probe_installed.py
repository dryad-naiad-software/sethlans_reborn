# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe step ``installed`` (Blender add-on spec, chunk 0, items 8 and 14; BA-AD-3).

Runs after ``--command extension install-file -r user_default`` put the
stand-in add-on into the scratch user folder::

    blender --background --factory-startup --python probe_installed.py -- <result.json>

It enables the add-on in the ``--factory-startup`` session, then reports the
package names, ``extension_path_user`` for the add-on and for its ``glue``
subpackage, and whether the preferences panel is found with the add-on's
name and with the subpackage's name as ``bl_idname``.
"""

import json
import sys
from pathlib import Path

import addon_utils
import bpy

PACKAGE = "bl_ext.user_default.sethlans"


def path_user(name):
    try:
        return {"path": bpy.utils.extension_path_user(name, create=True)}
    except (ValueError, TypeError) as exc:
        return {"error": "%s: %s" % (type(exc).__name__, exc)}


def prefs_found():
    addon = bpy.context.preferences.addons.get(PACKAGE)
    return addon is not None and addon.preferences is not None


def prefs_with(cls, bl_idname):
    """Re-register the preferences class with ``bl_idname``; is the panel found?"""
    bpy.utils.unregister_class(cls)
    cls.bl_idname = bl_idname
    bpy.utils.register_class(cls)
    return prefs_found()


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    result = {"blender": bpy.app.version_string}
    try:
        result["enable"] = sorted(bpy.ops.preferences.addon_enable(module=PACKAGE))
    except RuntimeError as exc:
        result["enable"] = ["ERROR: %s" % exc]
    mod = sys.modules.get(PACKAGE)
    result["enabled"] = mod is not None and addon_utils.check(PACKAGE)[1]
    if mod is not None:
        glue = sys.modules[PACKAGE + ".glue"]
        cls = mod.SethlansProbePreferences
        result.update({
            "module_name": mod.__name__,
            "glue_package": glue.GLUE_PACKAGE,
            "addon_package": glue.ADDON_PACKAGE,
            "path_user_addon": path_user(glue.ADDON_PACKAGE),
            "path_user_glue": path_user(glue.GLUE_PACKAGE),
            "prefs_with_addon_package": prefs_with(cls, glue.ADDON_PACKAGE),
            "prefs_with_glue_package": prefs_with(cls, glue.GLUE_PACKAGE),
        })
        prefs_with(cls, glue.ADDON_PACKAGE)
        try:
            result["disable"] = sorted(bpy.ops.preferences.addon_disable(module=PACKAGE))
        except RuntimeError as exc:
            result["disable"] = ["ERROR: %s" % exc]
    Path(argv[0]).write_text(json.dumps(result, indent=1), encoding="utf-8")


main()
