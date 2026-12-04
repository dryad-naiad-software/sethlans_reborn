# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A stand-in for the add-on (Blender add-on spec, chunk 0, items 8 and 14).

Same manifest as BA-AD-2 and the same package layout as BA-AD-1/-3: the
preferences class takes its ``bl_idname`` from ``glue.ADDON_PACKAGE``. It is
only installed into a scratch ``BLENDER_USER_RESOURCES`` by the probe.
"""

import bpy

from . import glue


class SethlansProbePreferences(bpy.types.AddonPreferences):
    bl_idname = glue.ADDON_PACKAGE

    def draw(self, context):
        self.layout.label(text="Sethlans probe")


def register():
    bpy.utils.register_class(SethlansProbePreferences)


def unregister():
    bpy.utils.unregister_class(SethlansProbePreferences)
