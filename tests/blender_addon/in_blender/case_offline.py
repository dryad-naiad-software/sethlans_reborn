# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Disconnect with Blender's online access off, in real Blender (BA-NET-7).

The runner starts this script without ``--online-mode``, so
``bpy.app.online_access`` is off::

    blender --background --factory-startup --python-exit-code 3 --python case_offline.py -- <result.json>
"""

import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import CASES, args, enable, expect, module  # noqa: E402

enable()


@CASES.case
def disconnect_offline_deletes_the_store():
    """BA-NET-7: with online access off, Disconnect deletes the store without a request and says the token stays valid."""
    expect(not bpy.app.online_access, "online access is on; the runner must start this script without --online-mode")
    store, plan = module("core.store"), module("glue.plan")
    folder = plan.user_folder()
    store.save(folder, store.Connection("https://192.0.2.10:8080", "ab" * 32, "sbt_" + "t" * 43, 7, "artist", "studio-pc"))
    outcome = bpy.ops.sethlans.disconnect()
    state = module("glue.state").STATE
    expect(outcome == {'FINISHED'} and not state.active, f"{outcome}, a task started: {state.active}")
    expect(not os.path.exists(os.path.join(folder, store.STORE_NAME)), "the store file is still there")
    expect("Revoke 'studio-pc'" in state.message, state.message)


CASES.run(args()[0])
