# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pairing operators (BA-NET-5, BA-NET-7).

1. **Connect…** opens a dialog with the manager's address and the pairing
   code; **Get a code** opens the manager's Connect Blender page.  On OK the
   code is checked, kept in module memory only (``STATE.pairing``) and the
   task fetches the certificate's fingerprint.
2. The panel shows the fingerprint; **It matches, connect** redeems the code
   over a connection pinned to it; **Cancel** forgets the code.
3. **Disconnect** (preferences) revokes this computer's token and deletes
   the store.  With online access off it deletes the store only, without a
   network call, and says the token stays valid until it is revoked on the
   manager (BA-NET-7: the file is deleted even when the call cannot be made).

Blender never remembers the code: its property is ``SKIP_SAVE``, the Connect
operator has no ``'REGISTER'`` in ``bl_options`` (a registered operator keeps
its last call, values included, in ``wm.operators``), and ``execute`` empties
the property before it returns, so the operator type's last-used values do
not hold it either.
"""

import bpy

from .._version import VERSION
from ..core import connection as core_connection
from ..core.errors import AddonError, StoreRefused
from ..core.pairing import normalize_address, normalize_code
from . import plan
from .operators import HIDDEN_ONCE, online, start, user_folder
from .state import STATE, Pairing

CONNECT_PAGE_PATH = "/connect-blender"
# Defined here rather than inside the annotations (pyflakes reads strings there as names).
ADDRESS = bpy.props.StringProperty(name="Manager address", description="Like https://192.0.2.10:8080")
CODE = bpy.props.StringProperty(name="Pairing code", options={'SKIP_SAVE'},
                                description="The 8-character code from the manager's Connect Blender page")
PAGE_ADDRESS = bpy.props.StringProperty(options=HIDDEN_ONCE)


class SETHLANS_OT_connect(bpy.types.Operator):
    """Pair Blender with a Sethlans manager using a code from its Connect Blender page"""

    bl_idname = "sethlans.connect"
    bl_label = "Connect…"
    bl_options = {'INTERNAL'}  # never 'REGISTER' (BA-NET-5)

    address: ADDRESS
    code: CODE

    def invoke(self, context, _event):
        if not online(self):
            return {'CANCELLED'}
        stored = plan.connection()
        if not self.address and stored is not None:
            self.address = stored.manager_url
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, _context):
        layout = self.layout
        layout.prop(self, "address")
        row = layout.row(align=True)
        row.prop(self, "code")
        row.operator(SETHLANS_OT_open_code_page.bl_idname, text="Get a code").address = self.address

    def execute(self, _context):
        code, self.code = self.code, ''
        if not online(self):
            return {'CANCELLED'}
        try:
            address, code = normalize_address(self.address), normalize_code(code, page=core_connection.CONNECT_PAGE)
        except AddonError as exc:
            self.report({'ERROR'}, exc.text)
            return {'CANCELLED'}
        self.address = address
        outcome = start(self, 'fingerprint', core_connection.fetch_fingerprint, address)
        if outcome == {'FINISHED'}:
            STATE.pairing = Pairing(address, code)
        return outcome


class SETHLANS_OT_open_code_page(bpy.types.Operator):
    """Open the manager's Connect Blender page, which shows a pairing code"""

    bl_idname = "sethlans.open_code_page"
    bl_label = "Get a code"
    bl_options = {'INTERNAL'}

    address: PAGE_ADDRESS

    def execute(self, _context):
        if not online(self):
            return {'CANCELLED'}
        try:
            address = normalize_address(self.address)
        except AddonError as exc:
            self.report({'ERROR'}, exc.text)
            return {'CANCELLED'}
        bpy.ops.wm.url_open(url=address + CONNECT_PAGE_PATH)
        return {'FINISHED'}


class SETHLANS_OT_confirm(bpy.types.Operator):
    """The fingerprint matches the manager's page: connect"""

    bl_idname = "sethlans.confirm"
    bl_label = "It matches, connect"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        pairing = STATE.pairing
        if pairing is None or pairing.fingerprint is None or not pairing.code:
            return {'CANCELLED'}
        folder = online(self) and user_folder(self)
        if not folder:
            return {'CANCELLED'}
        outcome = start(self, 'redeem', core_connection.redeem, pairing.address, pairing.fingerprint, pairing.code,
                        folder, VERSION, plan.blender_version_text())
        if outcome == {'FINISHED'}:
            pairing.code = None  # only the task has it now, and the task drops it when it ends
        return outcome


class SETHLANS_OT_disconnect(bpy.types.Operator):
    """Revoke this computer's token on the manager and forget the connection"""

    bl_idname = "sethlans.disconnect"
    bl_label = "Disconnect"
    bl_options = {'INTERNAL'}

    def execute(self, _context):
        folder = user_folder(self)
        if not folder:
            return {'CANCELLED'}
        if bpy.app.online_access:
            return start(self, 'disconnect', core_connection.disconnect, plan.connection(), folder)
        if STATE.active:
            self.report({'ERROR'}, "Wait until the running step ends, or cancel it.")
            return {'CANCELLED'}
        try:
            STATE.forget_here(folder, plan.connection())
        except (StoreRefused, OSError) as exc:
            self.report({'ERROR'}, getattr(exc, 'text', None) or str(exc))
            return {'CANCELLED'}
        self.report({'WARNING'}, STATE.message)
        return {'FINISHED'}


CLASSES = (SETHLANS_OT_connect, SETHLANS_OT_open_code_page, SETHLANS_OT_confirm, SETHLANS_OT_disconnect)
