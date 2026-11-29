# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The processes of the frozen install smoke (``tools/_install_smoke_teardown.py``,
``tools/_install_smoke_run.py``; setup-rebuild chunk 8f, issue #198).

Tear-down ends only what the smoke started: the launcher PID it spawned
and the processes found under it while it ran, one that lost its parent
included; never a process found by name, never a reused PID. A wait
fails at once when the launcher ends and names the last problem.
"""
import pytest

import _install_smoke_run as run_mod
from _install_smoke_teardown import ProcessTree
from _setup_smoke_proc import SmokeFailure


class FakeProc:
    """A process: its children (while it runs) and the signals it got."""

    def __init__(self, pid, children=(), *, reused=False, stubborn=False):
        self.pid = pid
        self.kids = list(children)
        self.running = not reused
        self.stubborn = stubborn
        self.signals = []

    def is_running(self):
        return self.running

    def children(self, recursive=False):
        assert recursive
        found = []
        for kid in self.kids:
            found += [kid] + kid.children(recursive=True)
        return found

    def terminate(self):
        self.signals.append("terminate")
        self.running = self.running and self.stubborn

    def kill(self):
        self.signals.append("kill")
        self.running = self.running and self.stubborn


def _wait_procs(procs, timeout):
    del timeout
    return [p for p in procs if not p.running], [p for p in procs if p.running]


def _tree(root):
    return ProcessTree(root.pid, process_type=lambda pid: root, wait_procs=_wait_procs)


def test_stop_ends_the_launcher_first_then_all_it_started_even_a_lost_child():
    """#198 + 8f brief: the launcher, then every process seen under it (one whose parent ended
    since is still ended); a process the smoke never saw under it is never touched."""
    caddy, tray = FakeProc(11), FakeProc(12)
    manager = FakeProc(10, [caddy])
    root = FakeProc(1, [manager, tray])
    unrelated = FakeProc(99)  # same name as a Sethlans program, but not under our launcher
    tree = _tree(root)
    tree.refresh()
    manager.kids = []  # caddy lost its parent: no longer listed under the launcher

    assert tree.stop(grace=0) == []

    assert root.signals == ["terminate"]
    assert all(p.signals == ["terminate"] for p in (manager, caddy, tray))
    assert unrelated.signals == []


def test_stop_never_signals_a_reused_pid_and_returns_what_survives_kill():
    """#198: a remembered PID now owned by another process is left alone; one that ignores
    terminate and kill is reported so the smoke fails loudly."""
    reused = FakeProc(20, reused=True)
    stubborn = FakeProc(21, stubborn=True)
    root = FakeProc(1, [reused, stubborn])
    tree = _tree(root)
    tree.seen.update({reused, stubborn})

    assert tree.stop(grace=0) == [stubborn]

    assert reused.signals == []
    assert stubborn.signals == ["terminate", "kill"]


def test_a_launcher_that_already_ended_leaves_nothing_to_stop():
    """#198: the launcher exited before the tree was taken; nothing is signalled."""
    import psutil

    def gone(pid):
        raise psutil.NoSuchProcess(pid)

    tree = ProcessTree(1, process_type=gone, wait_procs=_wait_procs)
    assert tree.root is None and tree.stop(grace=0) == []


class _Launcher:
    def __init__(self, code):
        self.code = code

    def poll(self):
        return self.code


def _run(code):
    run = run_mod.LauncherRun.__new__(run_mod.LauncherRun)
    run.proc = _Launcher(code)
    run.tree = _tree(FakeProc(1))
    return run


@pytest.fixture
def clock(mocker):
    """Time moves one poll per sleep; nothing really sleeps."""
    now = [0.0]
    mocker.patch.object(run_mod, "monotonic", side_effect=lambda: now[0])
    mocker.patch.object(run_mod, "sleep", side_effect=lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


def test_wait_for_returns_the_value_once_the_probe_has_no_problem(clock):
    """FR-UA-8: the smoke waits for each condition with a deadline (here the third poll passes)."""
    answers = iter([(None, ["not yet"]), (None, ["not yet"]), ("boot-1", [])])
    assert _run(None).wait_for("RUNNING", lambda: next(answers), 10) == "boot-1"


@pytest.mark.parametrize("code, message", [(1, "exited 1 while waiting for RUNNING: not yet"),
                                           (None, "no RUNNING within 2s: not yet")], ids=["exited", "deadline"])
def test_wait_for_fails_when_the_launcher_ends_or_time_runs_out(clock, code, message):
    """FR-UA-5, -8: a launcher that ends (a refusal, a tray that would not start) or never gets
    there fails the smoke with the last problem named."""
    with pytest.raises(SmokeFailure, match=message):
        _run(code).wait_for("RUNNING", lambda: (None, ["not yet"]), 2)
