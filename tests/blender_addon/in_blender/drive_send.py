# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Spec test 23's Blender side: pair with a real manager and send the open file as an animation.

Run by ``tests/e2e/test_blender_addon_send.py`` with the installed add-on and
a scratch copy of ``packable.blend``::

    blender --background --factory-startup --online-mode <packable.blend> --python-exit-code 3
            --python drive_send.py -- <input.json> <result.json>

``input.json`` holds ``url``, ``code`` (made through an admin session),
``fingerprint`` (the manager certificate's SHA-256, what the user reads on
the Connect Blender page), ``project_name`` and ``job_name``.

Pairing and sending run the add-on's own operators, as the panel's buttons
would: Connect, It matches, connect, then Send to farm with the panel's
fields set.  One thing is bypassed: in ``--background`` mode
``bpy.data.is_dirty`` is always ``True``, even right after
``wm.save_mainfile`` (Blender 4.5.8, by a probe run), so Send to farm would
stop on PF-E4.  While it runs, ``glue.scene_facts.read`` is wrapped to
return its own facts with only ``is_dirty`` set to ``False``; the file on
disk is the saved fixture copy.  ``read_is_dirty`` records what Blender
reported.

Timers do not run in background mode, so this script drives each task on
the main thread: it waits on the task's message queue (with a deadline),
applies the message (``STATE.apply``) and calls the add-on's timer callback
(``glue.timer.drain``), which applies anything else waiting.  A findings
pause is a failure: ``packable.blend`` gives none.  ``result.json`` gets
what the test checks: the state the panel is left in, not a message log.
"""

import dataclasses
import json
import os
import queue
import sys
import time
import traceback

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import args, disable, enable, module  # noqa: E402

FINGERPRINT_TIMEOUT = 60
REDEEM_TIMEOUT = 60
SEND_TIMEOUT = 600


def drive(state, timer, timeout):
    """Carry the running task's messages to the add-on until its final one is applied."""
    task = state.slot.current
    deadline = time.monotonic() + timeout
    while state.active:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            task.cancel()
            raise AssertionError(f"the {state.kind} task did not end within {timeout} s (stage: {state.stage})")
        try:
            message = task.messages.get(timeout=remaining)
        except queue.Empty:
            continue
        state.apply(message)
        timer.drain()  # the timer's callback: applies anything else waiting and redraws
        if state.paused:
            task.cancel()
            raise AssertionError(f"the send paused on findings: {[f.text for f in state.findings]}")
    task.thread.join(5)


def connect(state, timer, given):
    """Connect… then It matches, connect (BA-NET-5); the fingerprint the add-on fetched."""
    outcome = bpy.ops.sethlans.connect(address=given['url'], code=given['code'])
    assert outcome == {'FINISHED'}, f"Connect: {outcome}"
    drive(state, timer, FINGERPRINT_TIMEOUT)
    fetched = state.pairing.fingerprint if state.pairing is not None else None
    assert not state.message_is_error, f"fingerprint: {state.message}"
    assert fetched == given['fingerprint'], f"the add-on fetched {fetched}, the manager's page shows {given['fingerprint']}"
    outcome = bpy.ops.sethlans.confirm()
    assert outcome == {'FINISHED'}, f"It matches, connect: {outcome}"
    drive(state, timer, REDEEM_TIMEOUT)
    assert not state.message_is_error, f"redeem: {state.message}"
    return fetched, state.message


def facts_summary(facts):
    """The scene facts the send used, as plain JSON."""
    paths = {name: [item.path for item in getattr(facts, name)]
             for name in ('missing_files', 'unpackable', 'packable_files')}
    return dict(paths, engine=facts.engine, file_format=facts.file_format, frames=[facts.frame_start, facts.frame_end])


def set_fields(given):
    """The panel's fields: a new project, a 2-frame animation on the CPU, PNG."""
    props = bpy.context.window_manager.sethlans
    props.project_mode = 'NEW'
    props.project_name = given['project_name']
    props.job_name = given['job_name']
    props.render_mode = 'ANIMATION'
    props.frame_start, props.frame_end, props.frame_step = 1, 2, 1
    props.device = 'CPU'
    props.output_format = 'PNG'


def send(state, timer, given, result):
    """Send to farm (BA-PF-1, BA-UP-1), with background mode's ``is_dirty`` set to ``False`` in the facts."""
    set_fields(given)
    scene_facts = module("glue.scene_facts")
    original = scene_facts.read
    seen = []

    def read(context):
        facts = original(context)
        seen.append(facts)
        return dataclasses.replace(facts, is_dirty=False)

    scene_facts.read = read
    try:
        outcome = bpy.ops.sethlans.send()
    finally:
        scene_facts.read = original
    assert seen, "Send to farm did not read the scene facts"
    result['read_is_dirty'] = seen[-1].is_dirty
    result['facts'] = facts_summary(seen[-1])
    assert outcome == {'FINISHED'} and state.running('send'), (
        f"Send to farm: {outcome}; findings: {[(f.code, f.text) for f in state.findings]}")
    drive(state, timer, SEND_TIMEOUT)


def write(result_path, result):
    with open(result_path, 'w', encoding='utf-8') as handle:
        json.dump(result, handle, indent=1)


def main():
    input_path, result_path = args()[:2]
    with open(input_path, encoding='utf-8') as handle:
        given = json.load(handle)
    result = {}
    enable()
    state, timer = module("glue.state").STATE, module("glue.timer")
    try:
        result['fingerprint'], result['connected'] = connect(state, timer, given)
        send(state, timer, given, result)
        result['message'], result['sent'] = state.message, state.result
        result['project_mode'], result['project_id'] = state.form.get('project_mode'), state.form.get('project_id')
    except Exception:
        result['error'] = traceback.format_exc()[-3000:]
        raise
    finally:
        write(result_path, result)
        disable()


main()
