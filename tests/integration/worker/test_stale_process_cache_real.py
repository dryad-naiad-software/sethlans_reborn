# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #606: process scans with real processes and a planted stale ``psutil.process_iter()`` cache entry."""
import subprocess
import sys
import threading
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent.idle_detection import headless, started_programs, yield_monitor
from sethlans_worker_agent.render_rules import RenderRules
from sethlans_worker_agent.unreal_executor import process_runner, process_tree

# Not the venv redirector, which would put a second process between a test and its interpreter.
PYTHON = getattr(sys, '_base_executable', None) or sys.executable
IDLE = 'import sys; sys.stdin.read()'
PARENT = ('import subprocess, sys\n'
          f'child = subprocess.Popen([sys.executable, "-c", "{IDLE}"], stdin=subprocess.PIPE)\n'
          'print(child.pid, flush=True)\n'
          'child.wait()\n'  # reaped at once, so a killed child is gone on POSIX too
          'sys.stdin.read()\n')


class _Survives(psutil.Process):
    """The launched root, kept alive so its child still names it as parent (POSIX reparents orphans)."""

    def kill(self):
        pass

    def children(self, recursive=False):
        return []


@pytest.fixture()
def tree():
    """(parent Popen, child psutil.Process), both ours; both gone afterwards."""
    parent = subprocess.Popen([PYTHON, '-c', PARENT], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    child = None
    try:
        child = psutil.Process(int(parent.stdout.readline()))
        yield parent, child
    finally:
        if child is not None and child.is_running():
            child.kill()
        parent.kill()
        parent.communicate(timeout=30)


@pytest.fixture()
def one_look_at_the_stand_in(monkeypatch):
    """The stand-in root never goes, so one look at it is enough. The late child's wait stays the real one: it
    ends as soon as the child is gone, however busy the computer is (#956)."""
    real = process_tree.wait_gone

    def wait_gone(procs, timeout_s, root_pid=None):
        procs = list(procs)
        return real(procs, 0 if any(isinstance(p, _Survives) for p in procs) else timeout_s, root_pid)

    monkeypatch.setattr(process_tree, 'wait_gone', wait_gone)


def _stale(pid, name=None):
    """A ``Process`` as cached for an earlier owner of ``pid``."""
    proc = psutil.Process(pid)
    proc._ident = (pid, proc.create_time() - 100)
    proc._name = name
    return proc


def _plant(monkeypatch, pid, name=None):
    """Put a stale entry in psutil's cache and let every scan see only ``pid``."""
    stale = _stale(pid, name)
    monkeypatch.setattr(psutil, '_pmap', {pid: stale})
    monkeypatch.setattr(psutil, 'pids', lambda: [pid])
    assert psutil._pmap[pid] is stale and stale != psutil.Process(pid)  # fails loudly if psutil changes


def test_the_runner_default_scan_finds_a_late_child_behind_a_stale_entry(
        tree, monkeypatch, one_look_at_the_stand_in):
    """#606: the stale entry's ``ppid()`` raised, so the late child was neither killed nor reported."""
    parent, child = tree
    _plant(monkeypatch, child.pid)
    spec = SimpleNamespace(spill=None, ram_target=None, phase='render', first_output_dir=None,
                           on_first_output=None, excluded_images=frozenset())
    runner = process_runner.ProcessRunner(spec, windows=False, process_factory=_Survives, exit_wait_s=30)
    runner.proc = SimpleNamespace(pid=parent.pid, poll=parent.poll)
    survivors = runner._confirm()
    child.wait(timeout=10)
    assert [pid for pid, _exe in survivors] == [parent.pid]  # the stand-in root only


def test_a_late_child_on_a_reused_target_pid_is_killed_and_the_target_not_waited_on(
        tree, monkeypatch, one_look_at_the_stand_in):
    """#606: a gone target is no survivor, and the new process on its PID is compared by (pid, create_time)."""
    parent, child = tree
    monkeypatch.setattr(psutil, 'pids', lambda: [child.pid])
    snapshot = [_Survives(parent.pid), _stale(child.pid)]
    survivors = process_tree.confirm_fallback_exit(snapshot, frozenset(), timeout_s=30)
    child.wait(timeout=10)
    assert [pid for pid, _exe in survivors] == [parent.pid]


def test_a_child_of_a_stranger_on_a_reused_parent_pid_is_left_alone(tree, monkeypatch):
    """#606: a parent PID alone does not make a process ours; the parent must still be our target."""
    parent, child = tree
    monkeypatch.setattr(psutil, 'pids', lambda: [child.pid])
    assert process_tree.confirm_fallback_exit([_stale(parent.pid)], frozenset(), timeout_s=0.5) == ()
    assert child.is_running()


def test_the_yield_monitor_ignores_a_creative_app_name_cached_for_a_reused_pid(tree, monkeypatch):
    """#606: the cached name kept the monitor reporting an application that had closed."""
    _parent, child = tree
    monkeypatch.setattr('sethlans_worker_agent.render_rules.current', lambda: RenderRules(art_programs=('sethlans606app',)))
    monitor = yield_monitor.YieldMonitor(blender_pid=0, job_id=606, render_engine='CYCLES',
                                         manual_stop_event=threading.Event(), shutdown_event=threading.Event())
    monitor._started._running_before = set()  # the child was started during the render,
    monkeypatch.setattr(started_programs, '_is_own', lambda _proc: False)  # and not by the worker (#705)
    _plant(monkeypatch, child.pid, 'sethlans606app.exe')
    monitor._check_creative_app_launch()
    assert not monitor.yield_event.is_set()


def test_real_processes_below_the_worker_are_its_own(tree, monkeypatch):
    """#705: the whole tree, here a grandchild of this process; to another worker the same one is a stranger."""
    _parent, child = tree
    monkeypatch.setattr(started_programs, 'fresh_processes', lambda: [])  # not psutil.pids: parents() reads it too
    programs = started_programs.StartedPrograms([child.name().lower()])
    programs.note_running()
    monkeypatch.setattr(started_programs, 'fresh_processes', lambda: [psutil.Process(child.pid)])
    assert programs.art_program() is None
    monkeypatch.setattr(started_programs, 'os', SimpleNamespace(getpid=lambda: -1))
    assert programs.art_program() == child.name()


@pytest.mark.parametrize('check, cached', [(headless._is_headless_windows, 'explorer.exe'),
                                           (headless._is_headless_macos, 'WindowServer')])
def test_headless_detection_ignores_a_desktop_name_cached_for_a_reused_pid(tree, monkeypatch, check, cached):
    """#606: a cached desktop process name gave the wrong headless answer."""
    _parent, child = tree
    _plant(monkeypatch, child.pid, cached)
    assert check() is True
