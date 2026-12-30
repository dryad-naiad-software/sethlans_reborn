# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sethlans warm-up (Unreal foundation FR-UE-9, FR-UE-19, FR-UE-25).

Runs inside UE 5.8's embedded Python (3.11) with ``-ExecCmds="py <this file>"``
in an editor session (it needs a real editor world and Sequencer). Imports
only unreal, json, os, sys, time and pathlib; job data comes only from the
params file named by ``SETHLANS_UE_JOB_PARAMS`` (mode ``warmup``).

1. sets the preset's scalability **explicitly** (``Scalability <n>`` and every
   ``sg.*`` group): under the farm profile the editor starts at Epic (3),
   while the render uses the preset's level (Cinematic, 4, for the PoC);
2. loads every ``/Script/OptimusCore.OptimusDeformer`` asset (a class the
   project does not have finds none: zero deformers);
3. loads the map, opens the sequence and visits every ``step_frames`` stride
   frame, the first frame of every camera cut and the job's own frame(s)
   (a sequence piece, ``only_frames``: the frames it is given alone, at most
   256; the worker keeps the stride's visits within the time limit, #806),
   holding each ``step_seconds`` (time is set with ``set_global_position``,
   the 5.8 replacement of the deprecated ``set_current_time``, which is
   never used: a missing name fails the warm-up, #283). At the end of its
   time every visited shot start, every frame of the job itself and the last
   visited frame has Unreal compile all shaders of what is loaded then: the
   editor compiles only those it draws, a render asks for all of them
   (#820). Not covered: objects that exist only between those frames. When
   the calls and the visits still to come would take more than
   ``CALLS_UNTIL`` of the worker's limit (``time_limit_s``), the calls are
   left out and counted; every frame is still visited;
4. asks Unreal to finish everything it still prepares (meshes, textures,
   shaders), which blocks until it is ready; then up to ``ROUNDS`` times draws
   for ``hold_seconds`` and asks again, until an answer comes at once (under
   ``QUIET_S``). Drawing comes in between, because the graphics driver
   prepares what it needs only for what is drawn, and because drawing can
   bring new work (#814, #818). There is no time limit in here: the worker's
   own limit for the warm-up ends one that never gets ready;
5. logs ``[Warm] done, quitting`` (the success marker), writes
   ``result_path``, lets go of Unreal's objects and quits the editor
   (``quit_editor`` in a ``finally``).

Never keep one of Unreal's functions in a variable (``x = unreal.Class.function``):
call it where it is named. In UE 5.8.4 such a function object has no room for
the weak reference list its type claims to have, so Python can crash when it
collects one that is still held at the editor's end (#820).

With ``max_fps`` in the params (#786, Linux: ``warmup_frame_limit``) it first
limits the editor's frame rate, and logs and reports the limit Unreal itself
gives at the start and at the end, with the frames per second it drew.
"""
import sys
sys.dont_write_bytecode = True  # no cache file in the Unreal install; before every other import (#797)
import json  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402

import unreal  # noqa: E402

P = {}
T0 = time.time()
SG_GROUPS = ("ViewDistanceQuality", "AntiAliasingQuality", "ShadowQuality", "GlobalIlluminationQuality",
             "ReflectionQuality", "PostProcessQuality", "TextureQuality", "EffectsQuality", "FoliageQuality",
             "ShadingQuality", "LandscapeQuality")
FINISH_COMMAND = "Editor.AsyncAssetCompilationFinishAll"
FINISH_VARIABLE = "Editor.AsyncAssetCompilation"  # registered together with the command (UE 5.8.4)
QUIET_S = 1.0  # a finish that took less found nothing new
CALLS_UNTIL = 0.75  # of the time limit; the rest is for the editor's start before this script and for the finishes
ROUNDS = 5     # of drawing and finishing, after the first finish
state = {"i": 0, "last": 0.0, "done": False, "handle": None, "visits": [], "deformers": 0,
         "asking": False, "left_out": 0, "finishes": [], "quiet": False, "blocked_s": 0.0,
         "ticks": 0, "first_tick": 0.0, "limit": {}}
keep = []


def warm_log(msg):
    unreal.log(f"[Warm] {msg}")


def command(text):
    unreal.SystemLibrary.execute_console_command(None, text)


def set_scalability(level):
    level = max(0, min(4, int(level)))
    command(f"Scalability {level}")
    for group in SG_GROUPS:
        command(f"sg.{group} {level}")
    warm_log(f"scalability {level}")


def max_fps():
    """The frame rate limit Unreal has now, as Unreal gives it ('30'; '0' is no limit)."""
    return unreal.SystemLibrary.get_console_variable_string_value("t.MaxFPS")


def limit_frame_rate():
    if "max_fps" in P:
        command(f"t.MaxFPS {int(P['max_fps'])}")
        warm_log(f"frame limit at the start: t.MaxFPS {max_fps()}")


def report_frame_rate():
    if "max_fps" in P:
        seconds = time.time() - state["first_tick"] - state["blocked_s"]  # nothing is drawn while Unreal finishes
        rate = round(state["ticks"] / seconds, 1) if seconds > 0 else 0.0
        state["limit"] = {"max_fps": max_fps(), "frames_per_second": rate}
        warm_log(f"frame limit at the end: t.MaxFPS {state['limit']['max_fps']}, {rate} frames per second")


def load_deformers():
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.wait_for_completion()
    path = unreal.TopLevelAssetPath("/Script/OptimusCore", "OptimusDeformer")
    for data in registry.get_assets_by_class(path, True):  # an unknown class finds nothing: zero deformers
        keep.append(data.get_asset())
        warm_log(f"loaded {data.package_name}")
    warm_log(f"{len(keep)} deformers loaded")
    return len(keep)


def visit_list(first, last):
    if P.get("only_frames"):  # a sequence piece (FR-SW-6): the given frames only; no stride, no other cut
        return sorted({int(f) for f in P.get("frames", []) if first <= int(f) < last})[:256]
    step = max(1, int(P.get("step_frames", 24)))
    visits = set(range(first, last, step))
    for key in ("camera_cut_starts", "frames"):
        visits.update(int(f) for f in P.get(key, []) if first <= int(f) < last)
    return sorted(visits)


def set_time(frame):
    """UE 5.8's ``set_global_position`` only: the deprecated ``set_current_time`` is never a silent fallback."""
    params = unreal.MovieSceneSequencePlaybackParams()
    params.frame = unreal.FrameTime(unreal.FrameNumber(int(frame)))
    params.position_type = unreal.MovieScenePositionType.FRAME
    params.update_method = unreal.UpdatePositionMethod.SCRUB
    unreal.LevelSequenceEditorBlueprintLibrary.set_global_position(params, unreal.MovieSceneTimeUnit.DISPLAY_RATE)


def check_finish_command():
    """An unknown console command does nothing and says nothing, which would read as "everything is ready"."""
    if not unreal.SystemLibrary.get_console_variable_string_value(FINISH_VARIABLE):  # "0" is a value
        raise RuntimeError(f"This Unreal has no console variable {FINISH_VARIABLE}, so {FINISH_COMMAND} cannot be used.")


def check_shader_function():
    """A missing name fails before the map is loaded. The function is looked up again for every call, never kept."""
    if not callable(unreal.AutomationLibrary.finish_loading_before_screenshot):
        raise RuntimeError("unreal.AutomationLibrary.finish_loading_before_screenshot is not a function.")


def finish_all_shaders():
    """Its name says screenshot; it submits every missing shader of the loaded worlds and waits for them. It also
    waits for streamed textures, so it is not used to find out whether anything was left to finish."""
    unreal.AutomationLibrary.finish_loading_before_screenshot()


def ask_unreal_to_finish():
    """Everything Unreal is asked for in one finish; returns when it is ready."""
    command(FINISH_COMMAND)


def blocking(name, call):
    """Run a call that returns only when Unreal is ready; the seconds it took."""
    warm_log(f"{name} began")
    began = time.time()
    state["asking"] = True  # Unreal can call ``tick`` from inside the call
    try:
        call()
    finally:
        state["asking"] = False
    state["last"] = time.time()  # what is drawn next is timed from here
    took = state["last"] - began
    state["blocked_s"] += took
    warm_log(f"{name} took {took:.1f} s")
    return took


def compile_all_shaders():
    """Before the visited frame ``i - 1`` is left: a component exists only while its shot does, so not once for all."""
    if state["i"] == 0:
        return
    frame = state["visits"][state["i"] - 1]
    if state["i"] == len(state["visits"]) or frame in (*P.get("camera_cut_starts", []), *P.get("frames", [])):
        still = (len(state["visits"]) - state["i"]) * float(P.get("step_seconds", 4))
        if time.time() - T0 + still > CALLS_UNTIL * float(P["time_limit_s"]):
            state["left_out"] += 1
            if state["left_out"] == 1:
                warm_log(f"no time left to compile all shaders from frame {frame} on")
            return
        blocking(f"all shaders of frame {frame}", finish_all_shaders)


def finish_round():
    """One finish, timed; the last one ends the warm-up."""
    number = len(state["finishes"]) + 1
    took = blocking(f"finish {number}", ask_unreal_to_finish)
    state["finishes"].append(round(took, 1))
    state["quiet"] = number > 1 and took < QUIET_S
    if state["quiet"] or number > ROUNDS:
        report_frame_rate()
        finish(True)


def visit():
    state["last"] = time.time()  # read again: compiling the shaders of the frame before can take minutes
    frame = state["visits"][state["i"]]
    set_time(frame)
    warm_log(f"frame {frame}")
    state["i"] += 1
    if state["i"] >= len(state["visits"]):
        warm_log("stepped through")


def write_result(ok, error=""):
    try:
        with open(P["result_path"], "w", encoding="utf-8") as handle:
            json.dump({"ok": ok, "error": error[:2048], "visits": len(state["visits"]), "deformers": state["deformers"],
                       "script_s": round(time.time() - T0, 1), "python": sys.version.split()[0],
                       "finishes": state["finishes"], "quiet": state["quiet"],
                       "shaders_left_out": state["left_out"], **state["limit"]}, handle)
    except Exception as exc:
        unreal.log_warning(f"[Warm] result write failed: {exc}")


def finish(ok, error=""):
    if state["done"]:
        return
    state["done"] = True
    try:
        if state["handle"] is not None:
            unreal.unregister_slate_post_tick_callback(state["handle"])
        if ok:
            warm_log("done, quitting")
        else:
            unreal.log_error(f"[Warm] failed: {error}")
        write_result(ok, error)
    finally:
        state["handle"] = None  # nothing of Unreal's is held when it ends Python
        keep.clear()
        unreal.SystemLibrary.quit_editor()


def tick(_delta):
    if state["done"] or state["asking"]:
        return
    try:
        now = time.time()
        state["first_tick"] = state["first_tick"] or now
        state["ticks"] += 1
        wait = P.get("hold_seconds", 60) if state["finishes"] else P.get("step_seconds", 4)
        if now - state["last"] < float(wait):
            return
        if not state["finishes"]:
            compile_all_shaders()
        if state["i"] < len(state["visits"]):
            visit()
        else:
            finish_round()
    except Exception as exc:
        finish(False, str(exc))


def main():
    global P
    try:
        with open(os.environ["SETHLANS_UE_JOB_PARAMS"], encoding="utf-8") as handle:
            P = json.load(handle)
        check_finish_command()
        check_shader_function()
        limit_frame_rate()
        set_scalability(P.get("scalability", 4))
        state["deformers"] = load_deformers()
        unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(P["map"])
        warm_log("level loaded")
        sequence = unreal.load_asset(P["sequence"])
        if sequence is None:
            raise RuntimeError(f"Sequence {P['sequence']} not found.")
        unreal.LevelSequenceEditorBlueprintLibrary.open_level_sequence(sequence)
        set_scalability(P.get("scalability", 4))  # again, after the level and Sequencer came up
        first, last = sequence.get_playback_start(), sequence.get_playback_end()
        state["visits"] = visit_list(first, last)
        if not state["visits"]:
            raise RuntimeError("Nothing to visit in the sequence's playback range.")
        warm_log(f"stepping frames {first} to {last} ({len(state['visits'])} visits)")
        state["handle"] = unreal.register_slate_post_tick_callback(tick)
    except Exception as exc:
        finish(False, str(exc))


main()
