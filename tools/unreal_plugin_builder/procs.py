# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Processes of a build (UP-BLD-3): the guard before it starts, one logged run with a timeout that records its process
tree, and the cleanup that kills only that tree and what names this build's work folder (the private zenserver can
outlive the editor)."""
import os
import re
import subprocess
import time
from typing import NamedTuple

import psutil

from tools.unreal_plugin_builder.errors import BuildRefused

UE_NAMES = ("unrealeditor", "zenserver", "crashreportclient", "shadercompileworker", "unrealtraceserver",
            "unrealbuildtool", "automationtool", "ubaagent", "ubacli")
BUILD_TOOL_MARKERS = ("unrealbuildtool", "automationtool")
POLL_SECONDS = 1
KILL_WAIT_SECONDS = 60


class RunResult(NamedTuple):
    code: object  # the exit code, or None when the run was killed on its timeout
    timed_out: bool
    killed: tuple  # PIDs killed afterwards (the run's own tree, and processes naming the work folder)
    reasons: tuple = ()  # problems of the cleanup itself (the run did not end after its kill)


def _raw_line(proc) -> str:
    try:
        return " ".join(proc.info.get("cmdline") or proc.cmdline())
    except (psutil.Error, TypeError):
        return ""


def _line(proc) -> str:
    return _raw_line(proc).casefold()


def names_path(text, work, normcase=os.path.normcase) -> bool:
    """Whether ``text`` names the folder ``work`` itself or something inside it: the resolved path, either slash,
    ends at a slash, a quote, whitespace or the end of the text (so ``<work>2`` and a longer path that merely starts
    the same do not match). Case folds only where the OS does (``normcase``)."""
    needle = normcase(os.path.realpath(work)).replace("\\", "/")
    pattern = r"(?<![A-Za-z0-9._-])" + re.escape(needle) + r'(?=[/"\s]|$)'
    return re.search(pattern, normcase(text).replace("\\", "/")) is not None


def is_unreal_process(proc) -> bool:
    """An Unreal, Zen or build-tool process (``dotnet`` only with UBT or UAT on its command line)."""
    name = (proc.info.get("name") or "").casefold()
    if any(name.startswith(n) for n in UE_NAMES):
        return True
    return name.startswith("dotnet") and any(m in _line(proc) for m in BUILD_TOOL_MARKERS)


def refuse_if_running(iterate=psutil.process_iter, error=BuildRefused) -> None:
    """Raise ``error`` while any Unreal, Zen or build-tool process runs."""
    running = [(p.info["pid"], p.info.get("name")) for p in iterate(["pid", "name", "cmdline"])
               if is_unreal_process(p)]
    if running:
        raise error(f"Unreal, Zen or build-tool processes are running: {running}")


def kill_ours(work, iterate=psutil.process_iter) -> tuple:
    """Kill the Unreal-like processes whose command line names ``work`` (see ``names_path``)."""
    killed = []
    for proc in iterate(["pid", "name", "cmdline"]):
        if proc.info["pid"] != os.getpid() and is_unreal_process(proc) and names_path(_raw_line(proc), work):
            try:
                proc.kill()
                killed.append(proc.info["pid"])
            except psutil.Error:
                pass
    return tuple(killed)


class Tree:
    """Every process of one run's tree seen so far, as ``pid -> (create time, name)``: a PID that was reused is never
    killed, and children that outlive their parent still are."""

    def __init__(self, process=psutil.Process):
        self.process, self.seen = process, {}

    def note(self, pid) -> None:
        try:
            root = self.process(pid)
            members = [root] + root.children(recursive=True)
        except psutil.Error:
            return
        for proc in members:
            try:  # one process that is gone must not drop the others
                self.seen.setdefault(proc.pid, (proc.create_time(), proc.name()))
            except psutil.Error:
                pass

    def kill_all(self) -> tuple:
        killed = []
        for pid, (created, _name) in self.seen.items():
            try:
                proc = self.process(pid)
                if proc.create_time() == created:
                    proc.kill()
                    killed.append(pid)
            except psutil.Error:
                pass
        return tuple(killed)


def _end_root(proc) -> list:
    """Kill the started process itself (it may never have been noted) and wait for it; a wait that fails is a reason,
    never a hang."""
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        return [f"process {proc.pid} did not end {KILL_WAIT_SECONDS} s after its kill"]
    return []


def run_logged(argv, env, cwd, log_path, timeout, work, popen=subprocess.Popen, cleanup=kill_ours, tree=None,
               clock=time.monotonic) -> RunResult:
    """Run ``argv`` (a list, no shell) with stdout and stderr in ``log_path``, noting the process tree every second.
    On the timeout the tree is killed. Afterwards every living process of the tree and every leftover that names
    ``work`` is killed too."""
    tree, timed_out, code, reasons = tree or Tree(), False, None, []
    deadline = clock() + timeout
    with open(log_path, "wb") as log:
        proc = popen([str(a) for a in argv], env=env, cwd=str(cwd), stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL)
        try:
            while True:
                tree.note(proc.pid)
                try:
                    code = proc.wait(timeout=POLL_SECONDS)
                    break
                except subprocess.TimeoutExpired:
                    if clock() >= deadline:
                        timed_out = True
                        tree.kill_all()
                        reasons += _end_root(proc)
                        break
        except BaseException:  # an aborted run (Ctrl+C, a bug) leaves nothing running, nothing naming ``work``
            tree.kill_all()
            _end_root(proc)
            try:
                cleanup(work)
            except Exception:  # noqa: BLE001 - the sweep must never replace the original exception
                pass
            raise
    killed = tree.kill_all()
    return RunResult(code, timed_out, tuple(dict.fromkeys(killed + tuple(cleanup(work)))), tuple(reasons))
