# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The add-on's preferences: the connection and **Disconnect** (BA-UI-7, BA-NET-7).

``bl_idname`` is the add-on's top-level package (``ADDON_PACKAGE``), so
Blender finds the panel.  It has no properties of its own, so nothing is
stored in Blender's user preferences.
"""

import bpy

from ..core.tls_client import format_fingerprint
from . import ADDON_PACKAGE, plan
from .panel import NOT_CONNECTED_TEXT, lines
from .state import STATE

WIDTH = 90


class SethlansPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_PACKAGE

    def draw(self, _context):
        layout = self.layout
        stored = plan.connection()
        if STATE.message and STATE.kind == 'disconnect':
            lines(layout, STATE.message, WIDTH, 'ERROR' if STATE.message_is_error else 'INFO')
        if stored is None or not stored.has_token:
            lines(layout, STATE.store_problem or NOT_CONNECTED_TEXT, WIDTH)
            return
        col = layout.column(align=True)
        col.label(text=f"Manager: {stored.manager_url}")
        col.label(text=f"User: {stored.username}")
        col.label(text=f"This computer: {stored.computer_name}")
        col.label(text="Certificate fingerprint:")
        for line in format_fingerprint(stored.fingerprint):
            col.label(text=line, icon='BLANK1')
        row = layout.row()
        row.enabled = not STATE.active
        row.operator("sethlans.disconnect")
