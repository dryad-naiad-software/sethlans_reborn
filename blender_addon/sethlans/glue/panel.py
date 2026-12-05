# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The "Sethlans" panel in Output Properties (BA-UI-1, BA-UI-3..6).

What it draws follows ``STATE``: a pairing in progress (BA-NET-5), not
connected (BA-UI-3), the form (BA-UI-4), a send with its progress bar and
Cancel (BA-UI-5, the form read-only below it), or the outcome (BA-UI-6).
Findings show under the form with their files behind **Show files**.
"""

import bpy

from ..core.facts import ERROR, PROJECT_NEW, RENDER_STILL
from ..core.preflight import ONLINE_TEXT
from ..core.tls_client import format_fingerprint
from . import plan
from .operators import BROWSER_NOTE
from .state import STATE, wrap

ENGINE_NAMES = {
    'CYCLES': "Cycles", 'BLENDER_EEVEE': "Eevee", 'BLENDER_EEVEE_NEXT': "Eevee", 'BLENDER_WORKBENCH': "Workbench",
}
CHAR_PIXELS = 7  # an average character of the interface font at scale 1
NOT_CONNECTED_TEXT = "Not connected to a Sethlans manager."
CONFIRM_TEXT = "Check that this matches the fingerprint on the manager's Connect Blender page:"


def _chars(context):
    region = context.region
    scale = context.preferences.system.ui_scale or 1.0
    return int(region.width / (CHAR_PIXELS * scale)) - 4 if region is not None else 60


def lines(layout, text, width, icon='NONE'):
    """``text`` as labels of at most ``width`` characters; ``icon`` on the first."""
    col = layout.column(align=True)
    for number, line in enumerate(wrap(text, width)):
        col.label(text=line, icon=icon if number == 0 else 'BLANK1' if icon != 'NONE' else 'NONE')


def _message(layout, width):
    box = layout.box()
    lines(box, STATE.message, width, 'ERROR' if STATE.message_is_error else 'INFO')
    if not STATE.active:
        box.operator("sethlans.dismiss")


def _pairing(layout, width):
    pairing = STATE.pairing
    if STATE.running('redeem'):
        layout.label(text="Connecting…")
    elif pairing is not None and pairing.fingerprint:
        lines(layout, CONFIRM_TEXT, width)
        col = layout.box().column(align=True)
        for line in format_fingerprint(pairing.fingerprint):
            col.label(text=line)
        row = layout.row()
        row.operator("sethlans.confirm")
        row.operator("sethlans.cancel")
    else:
        layout.label(text="Reading the manager's certificate…")
        layout.operator("sethlans.cancel")


def _not_connected(layout, width):
    lines(layout, STATE.store_problem or NOT_CONNECTED_TEXT, width)
    layout.operator("sethlans.connect")
    if not bpy.app.online_access:
        lines(layout, ONLINE_TEXT, width, 'ERROR')


def _project(layout, props):
    layout.row().prop(props, "project_mode", expand=True)
    if props.project_mode == PROJECT_NEW:
        layout.prop(props, "project_name")
        return
    row = layout.row(align=True)
    row.prop(props, "project", text="")
    row.operator("sethlans.refresh", text="", icon='FILE_REFRESH')


def _frames(layout, props):
    layout.row().prop(props, "render_mode", expand=True)
    if props.render_mode == RENDER_STILL:
        layout.prop(props, "frame")
    else:
        col = layout.column(align=True)
        col.prop(props, "frame_start")
        col.prop(props, "frame_end")
        col.prop(props, "frame_step")
    layout.operator("sethlans.from_scene")


def _form(layout, context, enabled):
    props = context.window_manager.sethlans
    col = layout.column()
    col.enabled = enabled
    _project(col, props)
    col.prop(props, "job_name")
    _frames(col, props)
    engine = context.scene.render.engine
    col.label(text=f"Engine: {ENGINE_NAMES.get(engine, engine)} (change it in Render Properties)")
    col.prop(props, "device")
    col.prop(props, "output_format")


def _findings(layout, context, width):
    props = context.window_manager.sethlans
    box = layout.box()
    for found in STATE.findings:
        lines(box, found.text, width, 'ERROR' if found.level == ERROR else 'INFO')
        if props.show_files:
            for item in found.items:
                lines(box, f"{item.path} ({item.reason or item.kind})", width, 'BLANK1')
            if found.more:
                box.label(text=f"… and {found.more} more", icon='BLANK1')
    if any(found.items for found in STATE.findings):
        box.prop(props, "show_files")
    row = box.row()
    if STATE.paused:
        row.operator("sethlans.resume")
        row.operator("sethlans.cancel")
    elif STATE.asking:
        row.operator("sethlans.send", text="Send anyway").anyway = True
        row.operator("sethlans.dismiss", text="Back")
    elif not STATE.active:
        row.operator("sethlans.dismiss")


def _sending(layout):
    done, total = STATE.progress or (0, 0)
    layout.progress(factor=done / total if total else 0.0, type='BAR', text=STATE.stage or "Starting…")
    if not STATE.paused:
        layout.operator("sethlans.cancel")


def _sent(layout, width):
    result = STATE.result
    lines(layout, f"Sent: {result['job_name']} in project {result['project_name']}.", width, 'CHECKMARK')
    row = layout.row()
    row.operator("sethlans.open_job")
    row.operator("sethlans.dismiss")
    lines(layout, BROWSER_NOTE, width)


def _buttons(layout, width):
    row = layout.row()
    row.operator("sethlans.check")
    if bpy.app.online_access:
        row.operator("sethlans.send")
    else:
        lines(layout, ONLINE_TEXT, width, 'ERROR')


class SETHLANS_PT_output(bpy.types.Panel):
    """Send the open scene to a Sethlans render farm"""

    bl_label = "Sethlans"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'output'

    def draw(self, context):
        layout, width = self.layout, _chars(context)
        stored = plan.connection()
        if STATE.message and not STATE.result:
            _message(layout, width)
        if STATE.pairing is not None or STATE.running('redeem'):
            _pairing(layout, width)
        elif stored is None or not stored.has_token:
            _not_connected(layout, width)
        else:
            layout.label(text=f"Connected to {stored.manager_url} as {stored.username}.")
            self._connected(layout, context, width)

    @staticmethod
    def _connected(layout, context, width):
        sending = STATE.running('send')
        if sending:
            _sending(layout)
        elif STATE.result:
            _sent(layout, width)
            return
        if STATE.findings:
            _findings(layout, context, width)
        _form(layout, context, enabled=not sending)
        if not sending:
            _buttons(layout, width)
