# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #627: the clean-up without a Job Object also takes the members of the root's session."""
import os

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import process_runner, process_session, process_tree

from ._process_runner_world import World
from ._runner_fakes import ROOT_PID, FakePs

ZEN = '/ue/Engine/Binaries/Linux/zenserver'


def _session(table, sids):
    """The session of a root started at 50.0; ``table`` answers for the root's PID."""
    def factory(pid):
        if pid not in table:
            raise psutil.NoSuchProcess(pid)
        return table[pid]

    def getsid(pid):
        if pid not in sids:
            raise ProcessLookupError(pid)
        return sids[pid]
    return process_session.RootSession(ROOT_PID, 50.0, getsid, factory)


def test_an_orphan_that_no_snapshot_holds_is_killed():
    """#627: its parent is gone, so only the later look, by session, finds it."""
    orphan = FakePs(7, ctime=60.0)
    answers = iter([[], [orphan]])
    survivors = process_tree.confirm_fallback_exit(
        [], frozenset(), timeout_s=0, process_iter=lambda: next(answers, []), session=_session({}, {7: ROOT_PID}))
    assert orphan.killed and survivors == ()


@pytest.mark.parametrize('in_the_tree', [False, True])
def test_a_member_that_survives_the_kill_is_reported_once(in_the_tree):
    """#627: the tree, the session and the later look can all hold it."""
    stuck = FakePs(7, ctime=60.0)
    stuck.kill = lambda: None
    survivors = process_tree.confirm_fallback_exit(
        [stuck] if in_the_tree else [], frozenset(), timeout_s=0, process_iter=lambda: [stuck],
        session=_session({}, {7: ROOT_PID}))
    assert [pid for pid, _exe in survivors] == [7]


@pytest.mark.parametrize('proc, sids', [
    pytest.param(FakePs(7, ctime=60.0), {7: 4321}, id='another-session'),
    pytest.param(FakePs(7, ctime=60.0), {}, id='getsid-refused'),
    pytest.param(FakePs(os.getpid(), ctime=60.0), {os.getpid(): ROOT_PID}, id='the-worker'),
])
def test_what_is_not_the_roots_is_left_alone(proc, sids):
    """#627: the identity rules of the session search."""
    assert _session({}, sids).members([proc]) == []


class _Unreadable(FakePs):
    def create_time(self):
        raise psutil.AccessDenied(self.pid)


class _ZombieHolder(FakePs):
    def create_time(self):
        raise psutil.ZombieProcess(self.pid)


@pytest.mark.parametrize('holder, taken', [
    pytest.param(FakePs(ROOT_PID, ctime=50.0), True, id='still-the-root'),
    pytest.param(FakePs(ROOT_PID, ctime=90.0), False, id='a-stranger'),
    pytest.param(_Unreadable(ROOT_PID), False, id='unreadable'),
    pytest.param(_ZombieHolder(ROOT_PID), False, id='unreadable-zombie'),
])
def test_the_session_of_a_stranger_on_the_roots_pid_gives_nothing(holder, taken):
    """#627: an emptied session's ID can be handed out again."""
    member = FakePs(7, ctime=95.0)
    assert _session({ROOT_PID: holder}, {7: ROOT_PID}).members([member]) == ([member] if taken else [])


def test_a_stranger_that_takes_the_roots_pid_during_the_scan_is_seen():
    """#627: the root's PID is looked at after the scan, not before."""
    table = {}

    def scan():
        table[ROOT_PID] = FakePs(ROOT_PID, ctime=90.0)
        yield FakePs(7, ctime=95.0)
    assert _session(table, {7: ROOT_PID}).members(scan()) == []


def test_the_zenserver_in_the_session_is_spared():
    """#627: a session member that is the excluded image is neither killed nor waited on."""
    zen = FakePs(7, exe=ZEN, ctime=60.0)
    assert process_tree.confirm_fallback_exit([], frozenset({ZEN}), timeout_s=0, process_iter=lambda: [zen],
                                              session=_session({}, {7: ROOT_PID})) == ()
    assert not zen.killed


def _runner(world, *others):
    def factory(pid):
        if not world.procs[pid].alive:
            raise psutil.NoSuchProcess(pid)
        return world.procs[pid]
    return process_runner.ProcessRunner(world.spec(), popen=world.popen, windows=False, process_factory=factory,
                                        process_iter=lambda: list(others), exit_wait_s=0)


@pytest.mark.parametrize('stop_first', [True, False], ids=['stopped', 'exited-by-itself'])
def test_the_runner_notes_the_root_at_launch_and_searches_its_session(tmp_path, monkeypatch, stop_first):
    """#627: the wiring of the launch, the stop and the exit confirmation."""
    orphan = FakePs(7, ctime=60.0)
    world = World(tmp_path)
    monkeypatch.setattr(os, 'getsid', lambda pid: ROOT_PID, raising=False)
    runner = _runner(world, orphan)
    runner.start()
    if stop_first:
        runner._terminate()
        assert orphan.killed
    else:
        world.root.alive = False
        assert runner.confirm_exit() == () and orphan.killed


def test_without_getsid_there_is_no_session(monkeypatch):
    """#627: Windows has no ``os.getsid``; it uses the Job Object."""
    monkeypatch.delattr(os, 'getsid', raising=False)
    assert process_session.RootSession.note(ROOT_PID, FakePs) is None


def test_an_unreadable_root_start_time_gives_no_session(monkeypatch):
    """#627: without it no member could be told from a stranger."""
    monkeypatch.setattr(os, 'getsid', lambda pid: ROOT_PID, raising=False)
    assert process_session.RootSession.note(ROOT_PID, _Unreadable) is None
