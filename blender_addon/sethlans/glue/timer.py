# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The timer that carries the task's messages to the main thread (BA-UP-2).

``ensure()`` registers ``drain`` (``first_interval=0.1``, ``persistent=True``,
so a file load does not stop it) when a task starts.  ``drain`` applies the
waiting messages to ``STATE``, tags every Properties and Preferences editor of
every window for redraw, and returns 0.1, or ``None`` once the final message is applied.
``stop()`` removes it (unregister).
"""

import bpy

from .state import STATE

INTERVAL = 0.1
REDRAWN = frozenset({'PROPERTIES', 'PREFERENCES'})


def redraw():
    """Tag every ``PROPERTIES`` (the panel) and ``PREFERENCES`` (Disconnect) area of every window for redraw."""
    wm = bpy.context.window_manager
    for window in wm.windows if wm is not None else ():
        screen = window.screen
        for area in screen.areas if screen is not None else ():
            if area.type in REDRAWN:
                area.tag_redraw()


def drain():
    finished = STATE.drain()
    redraw()
    return None if finished else INTERVAL


def ensure():
    if not bpy.app.timers.is_registered(drain):
        bpy.app.timers.register(drain, first_interval=INTERVAL, persistent=True)


def stop():
    if bpy.app.timers.is_registered(drain):
        bpy.app.timers.unregister(drain)
