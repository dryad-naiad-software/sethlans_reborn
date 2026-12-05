# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The panel's send operators (BA-UI-4..6, BA-PF-1, BA-UP-1, BA-UP-5).

Check, Send to farm (and Send anyway), the resume after a findings pause,
Cancel, Refresh projects, Open job page, Dismiss and From scene.  Every
network action first checks ``bpy.app.online_access`` (BA-NET-1).  Tasks
start through ``STATE.start`` and the timer carries their messages back.
The pairing operators are in ``operators_connect.py``.
"""

import bpy

from ..core import connection as core_connection
from ..core import preflight, send
from ..core.facts import ERROR
from ..core.task import TaskBusy
from . import plan, scene_facts, timer
from .state import FRAME_KEYS, STATE

HIDDEN_ONCE = {'HIDDEN', 'SKIP_SAVE'}  # outside the annotations: pyflakes reads strings there as names
BROWSER_NOTE = "Your browser will warn about the manager's certificate, as it does for the web page."


def online(operator):
    """``True`` when Blender may go online; else the operator reports the BA-NET-1 text."""
    if bpy.app.online_access:
        return True
    operator.report({'ERROR'}, preflight.ONLINE_TEXT)
    return False


def user_folder(operator):
    """The add-on's user folder; ``None`` (reported) when Blender gives none."""
    folder = plan.user_folder()
    if folder is None:
        operator.report({'ERROR'}, plan.NOT_EXTENSION_TEXT)
    return folder


def start(operator, kind, target, *args):
    """Start the one task and the timer; ``{'FINISHED'}``, or ``{'CANCELLED'}`` while another task runs."""
    try:
        STATE.start(kind, target, *args)
    except TaskBusy as exc:
        operator.report({'ERROR'}, exc.text)
        return {'CANCELLED'}
    timer.ensure()
    return {'FINISHED'}


def refresh(ctx, connection, store_folder):
    """Task: check the token (``client-tokens/me/``), then fetch the projects; the check's answer."""
    info = core_connection.check(ctx, connection, store_folder)
    core_connection.refresh_projects(ctx, connection, store_folder)
    return info


class SETHLANS_OT_check(bpy.types.Operator):
    """Run the pre-flight check and list what it finds"""

    bl_idname = "sethlans.check"
    bl_label = "Check"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        found = preflight.evaluate(scene_facts.read(context), plan.build_plan(context), plan.connection(),
                                   STATE.slot.running())
        STATE.show_findings(found)
        return {'FINISHED'}


class SETHLANS_OT_send(bpy.types.Operator):
    """Pack a copy of the saved file and send it to the farm"""

    bl_idname = "sethlans.send"
    bl_label = "Send to farm"
    bl_options = {'INTERNAL'}

    anyway: bpy.props.BoolProperty(options=HIDDEN_ONCE)

    def execute(self, context):
        if not online(self):
            return {'CANCELLED'}
        facts, send_plan, stored = scene_facts.read(context), plan.build_plan(context), plan.connection()
        found = preflight.evaluate(facts, send_plan, stored, STATE.slot.running())
        if preflight.has_errors(found):
            STATE.show_findings(found)
            self.report({'ERROR'}, next(f.text for f in found if f.level == ERROR))
            return {'CANCELLED'}
        if found and not self.anyway:
            STATE.show_findings(found, asking=True)
            return {'FINISHED'}
        STATE.findings = []
        return start(self, 'send', send.run_send, facts, send_plan, stored)


class SETHLANS_OT_resume(bpy.types.Operator):
    """Go on with the send despite these warnings"""

    bl_idname = "sethlans.resume"
    bl_label = "Send anyway"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        task = STATE.slot.current
        if task is None or not STATE.paused:
            return {'CANCELLED'}
        STATE.paused, STATE.findings = False, []
        task.resume()
        return {'FINISHED'}


class SETHLANS_OT_cancel(bpy.types.Operator):
    """Stop the running step; a pairing in progress is forgotten"""

    bl_idname = "sethlans.cancel"
    bl_label = "Cancel"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        STATE.cancel_pairing()
        task = STATE.slot.current
        if STATE.active and task is not None:
            task.cancel()
        return {'FINISHED'}


class SETHLANS_OT_refresh(bpy.types.Operator):
    """Check the connection and fetch the manager's Blender projects"""

    bl_idname = "sethlans.refresh"
    bl_label = "Refresh projects"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        folder = online(self) and user_folder(self)
        if not folder:
            return {'CANCELLED'}
        return start(self, 'refresh', refresh, plan.connection(), folder)


class SETHLANS_OT_open_job(bpy.types.Operator):
    """Open the project's page on the manager in the web browser"""

    bl_idname = "sethlans.open_job"
    bl_label = "Open job page"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        if not online(self):
            return {'CANCELLED'}
        if not STATE.result:
            return {'CANCELLED'}
        bpy.ops.wm.url_open(url=STATE.result['url'])
        return {'FINISHED'}


class SETHLANS_OT_dismiss(bpy.types.Operator):
    """Clear the message and the list"""

    bl_idname = "sethlans.dismiss"
    bl_label = "Dismiss"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        STATE.clear_outcome()
        return {'FINISHED'}


class SETHLANS_OT_from_scene(bpy.types.Operator):
    """Use the scene's frames again"""

    bl_idname = "sethlans.from_scene"
    bl_label = "From scene"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        for key in FRAME_KEYS:
            STATE.form.pop(key, None)
        return {'FINISHED'}


CLASSES = (
    SETHLANS_OT_check, SETHLANS_OT_send, SETHLANS_OT_resume, SETHLANS_OT_cancel, SETHLANS_OT_refresh,
    SETHLANS_OT_open_job, SETHLANS_OT_dismiss, SETHLANS_OT_from_scene,
)
