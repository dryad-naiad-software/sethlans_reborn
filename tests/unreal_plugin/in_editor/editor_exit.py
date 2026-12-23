# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test 22, editor exit (UP-SND-3): killing only the editor process ends a running child as ``cancelled``.

``check_child.py`` (mode ``exit``) starts a ``refresh`` against this runner's loopback TLS listener and writes the
child's PID and work folder into its report. Once the listener has the request's first bytes the runner kills the
editor process it started (never its tree), waits for the child to exit and reads the child's ``status.json``:
end-of-file on its stdin must have cancelled it. The child's create time comes from the runner's process tree
(``procs.Tree``), noted before the kill, so a reused PID is never trusted.
"""
import json
import subprocess
import sys
from pathlib import Path

import psutil

import editor_runs as runs
from editor_loopback import Listener
from tests._moved_file import try_read
from tools.unreal_plugin_builder import load_test, procs

LISTEN_SECONDS = 240
REPORT_SECONDS = 30
CHILD_END_SECONDS = 30


def judge_exit(status) -> tuple:
    """``(passed, why)``: the child's last status must be ``cancelled``."""
    state = status.get("state") if isinstance(status, dict) else None
    if state != "cancelled":
        return False, f"the child ended {state!r}, not 'cancelled'; its status: {status!r}"
    return True, ""


def read_status(work) -> dict:
    try:
        return json.loads((Path(work) / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _child_info(report_text) -> tuple:
    """``(pid, work folder)`` from the script's report, or a why."""
    try:
        child = json.loads(report_text)["evidence"]["child"]
        return int(child["pid"]), str(child["work"]), ""
    except (ValueError, KeyError, TypeError):
        return 0, "", "the editor wrote no report naming the child"


def _end_child(pid, created, timeout, process=psutil.Process):
    """``(ended, why)``: wait for the child (the same PID and create time) to exit."""
    try:
        child = process(pid)
        if child.create_time() != created:
            return True, ""  # the PID is another process now: the child is gone
        child.wait(timeout)
    except psutil.TimeoutExpired:
        return False, f"the child {pid} was still running {timeout} s after the editor was killed"
    except psutil.AccessDenied as exc:
        return False, f"the child {pid} cannot be watched: {exc}"
    except psutil.Error:
        return True, ""
    return True, ""


def _judge_after_kill(tree, pid, work) -> tuple:
    created = tree.seen.get(pid, (None,))[0]
    if created is None:
        return False, f"the child {pid} was not in the editor's process tree"
    ended, why = _end_child(pid, created, CHILD_END_SECONDS)
    if not ended:
        return False, why
    return judge_exit(read_status(work))


def run_exit(s: runs.Session, params, timeout=LISTEN_SECONDS) -> tuple:
    """Run the editor, kill it when the listener has the request, judge the child; ``(passed, why)``."""
    folder = s.work / "runs" / "t22-exit"
    folder.mkdir(parents=True)
    with Listener(s.work / "tls") as listener:
        env, report = runs.run_env(s, folder, dict(params, mode="exit", manager_url=listener.url,
                                                   fingerprint=listener.fingerprint))
        argv = runs.commandlet_argv(s, s.scripts / "check_child.py", folder / "editor.log", load_test.free_port())
        runs.before_launch()
        tree = procs.Tree()
        try:
            with open(folder / "stdout.log", "wb") as log:
                editor = subprocess.Popen([str(a) for a in argv], env=env, cwd=str(s.work), stdout=log,
                                          stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
                try:
                    return _watch(editor, listener, tree, report, timeout)
                finally:
                    _end(editor, tree, s.work)
        except OSError as exc:
            return False, f"the editor could not be started or ended: {exc}"


def _watch(editor, listener, tree, report, timeout) -> tuple:
    def request_or_exit():
        tree.note(editor.pid)
        return listener.got_request.is_set() or editor.poll() is not None

    runs.wait_for(request_or_exit, timeout, interval=0.5)
    if not listener.got_request.is_set():
        return False, f"no request reached the listener (the editor exit code is {editor.poll()})"
    read = (None, "")

    def report_read():  # #680: the report is moved into place, so wait until it can be read
        nonlocal read
        read = try_read(report)
        return read[0] is not None

    if not runs.wait_for(report_read, REPORT_SECONDS):
        return False, f"the editor wrote no report after the child started (the report {read[1]})"
    pid, work, why = _child_info(read[0])
    if why:
        return False, why
    tree.note(editor.pid)
    if editor.poll() is not None:
        return False, f"the editor ended by itself (exit code {editor.poll()}) before it could be killed"
    editor.kill()  # only the editor, never its tree: the child must end by itself
    try:
        editor.wait(procs.KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        return False, f"the editor did not end {procs.KILL_WAIT_SECONDS} s after its kill"
    passed, why = _judge_after_kill(tree, pid, work)
    if not passed:
        return False, why
    return runs.judge(report, 22)


def _end(editor, tree, work):
    """Kill what is left of the editor's tree (the child too if it is still alive), then what names the work folder."""
    tree.note(editor.pid)
    if editor.poll() is None:
        editor.kill()
        try:
            editor.wait(procs.KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass
    tree.kill_all()
    killed = procs.kill_ours(work)
    if killed:
        print(f"killed leftover processes after the exit run: {list(killed)}", file=sys.stderr)
