# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe step ``ui``: the items background mode cannot answer (chunk 0, items 6, 10, 15).

Runs with a window, by hand on a desktop, never in CI::

    blender --factory-startup --enable-event-simulate <copy of mixed.blend>
            --python probe_ui.py -- <result.json> <scratch save path>

``--enable-event-simulate`` makes Blender ignore the real mouse and keyboard,
so nothing typed on the desktop reaches the probe.
A persistent timer walks the steps below, one per tick, writes the result
and quits; a second timer quits after ``DEADLINE`` seconds whatever happens.

- 6: set a ``WindowManager`` property; ``is_dirty`` after; saved bytes and the
  value after reloading the saved file.
- 10: a ``persistent=True`` timer and a plain one across a file load; draws of
  the Properties editor after ``Area.tag_redraw()``.
- 15: a window scene switch: ``is_dirty`` after it, and the scene a
  background child loads from the saved file.
"""

import json
import subprocess
import sys
from pathlib import Path

import bpy

DEADLINE = 25.0
VALUE = "SETHLANS_WM_VALUE_7f3c"
ARGV = sys.argv[sys.argv.index("--") + 1:]
RESULT, SAVE_AS = Path(ARGV[0]), Path(ARGV[1])
R = {"blender": bpy.app.version_string}
STATE = {"draws": 0, "persist_ticks": 0, "plain_ticks": 0}


class SethlansProbeProps(bpy.types.PropertyGroup):
    job_name: bpy.props.StringProperty()


def count_draw():
    STATE["draws"] += 1


def persistent_tick():
    STATE["persist_ticks"] += 1
    return 0.1


def plain_tick():
    STATE["plain_ticks"] += 1
    return 0.1


def window():
    return bpy.context.window_manager.windows[0]


def s_setup():
    bpy.utils.register_class(SethlansProbeProps)
    bpy.types.WindowManager.sethlans_probe = bpy.props.PointerProperty(type=SethlansProbeProps)
    STATE["handler"] = bpy.types.SpaceProperties.draw_handler_add(count_draw, (), "WINDOW", "POST_PIXEL")
    R["start"] = {"is_dirty": bpy.data.is_dirty, "scene": window().scene.name,
                  "scenes": [s.name for s in bpy.data.scenes]}


def s_wm_set():
    bpy.context.window_manager.sethlans_probe.job_name = VALUE


def s_wm_dirty():
    R["item6_is_dirty_after_wm_property"] = bpy.data.is_dirty


def s_scene_switch():
    others = [s for s in bpy.data.scenes if s != window().scene]
    if others:
        window().scene = others[0]
    R["item15_switched_to"] = window().scene.name


def s_scene_child():
    R["item15_is_dirty_after_switch"] = bpy.data.is_dirty
    expr = "import bpy; print('PROBE_SCENE', bpy.context.scene.name)"
    done = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", bpy.data.filepath,
                           "--python-expr", expr], capture_output=True, text=True, timeout=60)
    lines = [x for x in done.stdout.splitlines() if x.startswith("PROBE_SCENE")]
    R["item15_background_child_scene"] = lines[0].split(" ", 1)[1] if lines else done.stdout[-300:]
    STATE["draws_idle"] = STATE["draws"]


def s_tag_redraw():
    STATE["draws_before_tag"] = STATE["draws"]
    tagged = 0
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "PROPERTIES":
                area.tag_redraw()
                tagged += 1
    R["item10_properties_areas_tagged"] = tagged
    R["item10_idle_draws_between_ticks"] = STATE["draws"] - STATE["draws_idle"]


def s_reload():
    R["item10_draws_after_tag"] = STATE["draws"] - STATE["draws_before_tag"]
    bpy.app.timers.register(persistent_tick, first_interval=0.1, persistent=True)
    bpy.app.timers.register(plain_tick, first_interval=0.1)
    bpy.ops.wm.save_as_mainfile(filepath=str(SAVE_AS), compress=False, copy=True)
    R["item6_value_in_saved_bytes"] = VALUE.encode() in SAVE_AS.read_bytes()
    bpy.ops.wm.open_mainfile(filepath=str(SAVE_AS))


def s_after_reload():
    STATE["ticks_at_load"] = (STATE["persist_ticks"], STATE["plain_ticks"])


def s_report():
    R["item6_value_after_reload"] = bpy.context.window_manager.sethlans_probe.job_name
    R["item10_persistent_registered_after_load"] = bpy.app.timers.is_registered(persistent_tick)
    R["item10_plain_registered_after_load"] = bpy.app.timers.is_registered(plain_tick)
    R["item10_persistent_ticks_after_load"] = STATE["persist_ticks"] - STATE["ticks_at_load"][0]
    R["item10_runner_timer_survived_load"] = True  # this step runs from a persistent timer


STEPS = [s_setup, s_wm_set, s_wm_dirty, s_scene_switch, s_scene_child,
         s_tag_redraw, s_reload, s_after_reload, s_report]


def finish():
    R["steps_done"] = STATE.get("step", 0)
    RESULT.write_text(json.dumps(R, indent=1), encoding="utf-8")
    bpy.ops.wm.quit_blender()


def runner():
    i = STATE.setdefault("step", 0)
    if i >= len(STEPS):
        finish()
        return None
    try:
        STEPS[i]()
    except Exception as exc:  # record the step that failed and stop
        R["error"] = "%s: %s: %s" % (STEPS[i].__name__, type(exc).__name__, exc)
        finish()
        return None
    STATE["step"] = i + 1
    return 0.5


def deadline():
    R["error"] = R.get("error") or "deadline reached at step %s" % STATE.get("step")
    finish()


bpy.app.timers.register(runner, first_interval=1.0, persistent=True)
bpy.app.timers.register(deadline, first_interval=DEADLINE, persistent=True)
