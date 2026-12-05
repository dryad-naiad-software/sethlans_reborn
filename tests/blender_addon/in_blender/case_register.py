# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Spec tests 19 and 22a in real Blender: register, unregister, the timer, the Connect operator.

::

    blender --background --factory-startup --online-mode --python-exit-code 3 --python case_register.py -- <result.json>
"""

import os
import socket
import sys
import threading
import time

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import CASES, PACKAGE, args, disable, enable, expect, module  # noqa: E402

HOUR = 60 * 60
OLD = "0" * 32
FRESH = "f" * 32
OLD_TMP = ".connection.json.0000000000000000.tmp"
FRESH_TMP = ".connection.json.ffffffffffffffff.tmp"
CODE = "ABCD-EFGH"
JOIN = 15


def sethlans_threads():
    return [t for t in threading.enumerate() if t.name.startswith("sethlans-") and t.is_alive()]


def user_folder():
    return bpy.utils.extension_path_user(PACKAGE, create=True)


@CASES.case
def register_cleans_user_folder():
    """BA-AD-4: register removes outbox folders older than an hour and stale store temporaries, nothing else."""
    enable()
    folder = user_folder()
    old_time = time.time() - 2 * HOUR
    for name in (OLD, FRESH):
        os.makedirs(os.path.join(folder, "outbox", name), exist_ok=True)
    for name in (OLD_TMP, FRESH_TMP):
        with open(os.path.join(folder, name), 'wb') as handle:
            handle.write(b"{}")
    os.utime(os.path.join(folder, "outbox", OLD), (old_time, old_time))
    os.utime(os.path.join(folder, OLD_TMP), (old_time, old_time))
    disable()
    enable()
    left = sorted(os.listdir(os.path.join(folder, "outbox"))), sorted(n for n in os.listdir(folder) if n.endswith(".tmp"))
    expect(left == ([FRESH], [FRESH_TMP]), f"left after register: {left}")


@CASES.case
def names_of_the_installed_addon():
    """BA-AD-3, test 19: the preferences' bl_idname is the installed module; the store folder is the extension's."""
    prefs = bpy.context.preferences.addons[PACKAGE].preferences
    expect(prefs is not None and type(prefs).bl_idname == PACKAGE, f"preferences: {prefs!r}")
    folder = module("glue.plan").user_folder()
    expect(folder == user_folder(), f"{folder} is not {user_folder()}")
    tail = os.path.normpath(folder).split(os.sep)[-4:]
    expect(tail == ["extensions", ".user", "user_default", "sethlans"], f"store folder ends with {tail}")


@CASES.case
def panel_and_fields_registered():
    """BA-UI-1, BA-UI-2: the panel is in Output Properties; the fields are wm.sethlans."""
    panel = bpy.types.SETHLANS_PT_output
    expect((panel.bl_space_type, panel.bl_region_type, panel.bl_context) == ('PROPERTIES', 'WINDOW', 'output'),
           "panel place")
    expect(hasattr(bpy.context.window_manager, "sethlans"), "no wm.sethlans")


@CASES.case
def timer_drains_messages():
    """BA-UP-2: drain applies the task's messages to module memory and ends after the final one."""
    state, timer = module("glue.state").STATE, module("glue.timer")

    def target(ctx):
        ctx.stage("Working")
        return {'addon_version': "9.9.9"}

    task = state.start('refresh', target)
    timer.ensure()
    expect(bpy.app.timers.is_registered(timer.drain), "timer not registered")
    task.thread.join(JOIN)
    expect(timer.drain() is None, "drain did not end after the final message")
    expect((state.stage, state.manager_addon_version) == ("Working", "9.9.9"), "messages not applied")
    timer.stop()


@CASES.case
def unregister_stops_everything():
    """BA-AD-4, test 19: disable cancels the task, kills its packing child, removes the timer; enable again works."""
    state, timer, pack_child = module("glue.state").STATE, module("glue.timer"), module("core.pack_child")
    log = os.path.join(bpy.app.tempdir, "child.log")
    children = []

    def keep(proc):
        children.append(proc)
        state.slot.current.ctx.set_child(proc)

    def target(ctx):
        argv = [bpy.app.binary_path, "--background", "--factory-startup", "--python-expr",
                "import time\nwhile True: time.sleep(1)"]
        return pack_child.run_child(argv, log, ctx.cancel_event, on_start=keep)

    state.start('send', target)
    timer.ensure()
    deadline = time.monotonic() + JOIN
    while not children and time.monotonic() < deadline:
        state.slot.current.thread.join(0.1)  # waits for the child to start, never sleeps blindly
    expect(children, "the child did not start")
    drain = timer.drain
    disable()
    expect(children[0].poll() is not None, "the packing child still runs")
    expect(not sethlans_threads(), f"threads left: {sethlans_threads()}")
    expect(not bpy.app.timers.is_registered(drain), "timer still registered")
    expect(not hasattr(bpy.types.WindowManager, "sethlans"), "wm.sethlans still registered")
    enable()
    disable()
    enable()


@CASES.case
def connect_code_not_remembered():
    """BA-NET-5, test 22a: Connect has no 'REGISTER'; a UI-path call leaves the code in no operator memory."""
    expect('REGISTER' not in bpy.types.SETHLANS_OT_connect.bl_options, "Connect has 'REGISTER'")
    with socket.socket() as sock:  # a closed loopback port: the fingerprint task fails at once
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    outcome = bpy.ops.sethlans.connect('EXEC_DEFAULT', True, address=f"https://127.0.0.1:{port}", code=CODE)
    expect(outcome == {'FINISHED'}, f"connect: {outcome}")
    wm = bpy.context.window_manager
    held = [op.bl_idname for op in wm.operators if getattr(op.properties, "code", None) == CODE]
    expect(not any(op.bl_idname == "SETHLANS_OT_connect" for op in wm.operators), "Connect is in wm.operators")
    expect(not held, f"operators holding the code: {held}")
    expect(wm.operator_properties_last("sethlans.connect").code == "", "the last-used values hold the code")
    state = module("glue.state").STATE
    bpy.ops.sethlans.cancel()
    state.slot.current.thread.join(JOIN)
    expect(state.pairing is None, "the code is still in module memory after Cancel")


CASES.run(args()[0])
disable()
