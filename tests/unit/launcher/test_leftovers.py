# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Waiting for and ending what an earlier launcher left, with fake processes and a fake clock (#610)."""
from __future__ import annotations

import contextlib
import os

import psutil
import pytest

from launcher import leftovers, record_file
from launcher.children_record import ChildrenRecord
from tests.unit.launcher._record_fakes import System, entry


class Clock:
    now = 0.0

    def __call__(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds


@pytest.fixture
def world(mocker, settings_dir):
    """Fake processes; ``world.killed`` in order. A kill removes the process unless its PID is in ``stubborn``."""
    system = System(mocker)
    system.killed, system.stubborn, system.listed = [], set(), []
    system.clock = Clock()

    def _process(pid=None):
        process = system._process(pid)
        if pid is not None:
            def _kill():
                system.killed.append(pid)
                if pid not in system.stubborn:
                    system.table.pop(pid)
            process.kill, process.suspend, process.resume = _kill, lambda: None, lambda: None
        return process

    leftovers.psutil.Process.side_effect = _process  # one psutil module for both
    mocker.patch.object(leftovers, "processes_below", side_effect=lambda root: system.listed.append(root.pid) or [])
    return system


def _close(world, record, **kwargs):
    return leftovers.close_earlier(record, wait=world.clock.wait, clock=world.clock, **kwargs)


def _record(settings_dir, world, *roles):
    entries = []
    for pid, role in enumerate(roles, start=100):
        world.add(pid=pid)
        entries.append(entry(role, pid=pid))
    return ChildrenRecord(settings_dir, entries)


def test_they_get_35_s_and_then_only_tray_and_caddy_die_alone(world, settings_dir):
    """#610: waited for first; the worker, manager and setup children go with what is below
    them, the tray and Caddy alone, Caddy last."""
    record = _record(settings_dir, world, "caddy", "tray", "worker", "manager", "setup", "unattended_setup")
    said = []

    assert _close(world, record, on_waiting=lambda: said.append(world.clock.now)) == []

    assert world.killed == [101, 102, 103, 104, 105, 100]
    assert world.listed == [102, 103, 104, 105]
    assert said == [0.0] and world.clock.now >= 35.0
    assert record.listed() == () and not record.blocked


def test_children_that_end_by_themselves_are_not_killed_and_caddy_is_not_waited_for(world, settings_dir):
    """#610: the wait ends as soon as they are gone."""
    record = _record(settings_dir, world, "worker", "caddy")

    def _wait(seconds):
        world.table.pop(100, None)
        world.clock.wait(seconds)

    assert leftovers.close_earlier(record, wait=_wait, clock=world.clock) == []

    assert world.killed == [101] and world.clock.now < 1.0


def test_what_cannot_be_ended_stays_on_record_and_is_named(world, settings_dir):
    """#610: kept for the next start, and the reason names the role, no PID."""
    record = _record(settings_dir, world, "worker", "tray")
    world.stubborn.add(100)

    left = _close(world, record)

    assert left == ["worker"] and record.blocked
    assert [e.role for e in record.listed()] == ["worker"]
    assert "the worker" in leftovers.blocked_reason(left) and "100" not in leftovers.blocked_reason(left)


@pytest.mark.parametrize("change, dropped", [
    ({"exe": "/usr/bin/other"}, False), ({"user": "someone"}, False), ({"user": psutil.AccessDenied()}, False),
    ({"mark": entry(started=900.0).mark}, True), (None, True),
], ids=["other-program", "other-account", "doubt", "reused-pid", "missing"])
def test_what_is_not_ours_is_never_touched(world, settings_dir, change, dropped):
    """#610: no wait, no kill; only an entry seen to be gone leaves the record."""
    record = _record(settings_dir, world, "worker")
    if change is None:
        world.table.pop(100)
    else:
        world.table[100].update(change)
    said = []

    assert _close(world, record, on_waiting=lambda: said.append(True)) == []

    assert world.killed == [] and said == [] and world.clock.now == 0.0
    assert (record.listed() == ()) is dropped


def test_the_tests_are_made_again_right_before_each_kill(mocker, world, settings_dir):
    """#610: the program changed between the listing and the kill: not killed."""
    record = _record(settings_dir, world, "worker")
    mocker.patch.object(leftovers, "processes_below",
                        side_effect=lambda root: world.table[100].update(exe="/bin/other") or [])

    assert _close(world, record) == ["worker"]
    assert world.killed == []


def test_a_quit_during_the_wait_leaves_the_record_as_it_is(world, settings_dir):
    """#610: the wait raises; nothing is killed and the entry stays."""
    record = _record(settings_dir, world, "worker")

    def _quit(_seconds):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        leftovers.close_earlier(record, wait=_quit, clock=world.clock)

    assert world.killed == [] and len(record.listed()) == 1


def test_only_the_first_reading_is_ever_a_candidate(world, settings_dir, mocker):
    """#610: the new tray is in the record but was not in the first reading."""
    record = _record(settings_dir, world)
    world.add(pid=200)
    mocker.patch.object(record, "listed", return_value=(entry("tray", pid=200),))

    assert _close(world, record) == [] and world.killed == []


def test_a_running_recorded_launcher_means_nothing_is_stopped(world, settings_dir):
    """#610: still there after 5 s of checks: no record is handed out, the file is untouched."""
    world.add(pid=50)
    world.add(pid=100)
    record_file.write(settings_dir, entry("launcher", pid=50), [entry(pid=100)])
    before = record_file.record_path(settings_dir).read_bytes()

    assert leftovers.take_over(settings_dir, wait=world.clock.wait, clock=world.clock) is None

    assert world.clock.now >= 5.0 and world.killed == []
    assert record_file.record_path(settings_dir).read_bytes() == before


@pytest.mark.parametrize("pid", [50, None], ids=["ending-launcher", "this-process"])
def test_an_ending_launcher_or_this_one_does_not_count(world, settings_dir, pid):
    """#610: gone within the 5 s, or the entry names this very process."""
    world.add(pid=50)
    record_file.write(settings_dir, entry("launcher", pid=pid or os.getpid()), [entry(pid=100)])

    def _wait(seconds):
        world.table.pop(50, None)
        world.clock.wait(seconds)

    record = leftovers.take_over(settings_dir, wait=_wait, clock=world.clock)

    assert record.earlier == (entry(pid=100),) and world.clock.now < 1.0


def test_a_command_that_cannot_end_something_says_so(mocker, settings_dir):
    """#610: --reset-setup and --remove-data change nothing then."""
    mocker.patch.object(leftovers, "close_earlier", return_value=["manager"])

    with pytest.raises(leftovers.StillRunning, match="the manager.*Nothing was changed"):
        leftovers.require_closed(ChildrenRecord(settings_dir))


@pytest.mark.parametrize("ending", ["changed", "denied", "interrupted"])
def test_what_is_not_killed_is_never_left_suspended(mocker, world, settings_dir, ending):
    """#610: a worker that stays runs on, whatever broke the kill off."""
    record = _record(settings_dir, world, "worker")
    calls = []
    process = leftovers.psutil.Process(100)
    process.suspend, process.resume = lambda: calls.append("suspend"), lambda: calls.append("resume")
    process.kill = mocker.Mock(side_effect=psutil.AccessDenied())
    mocker.patch.object(leftovers.psutil, "Process", return_value=process)

    def _list(_root):
        if ending == "changed":
            world.table[100].update(exe="/bin/other")
        if ending == "interrupted":
            raise KeyboardInterrupt
        return []

    mocker.patch.object(leftovers, "processes_below", side_effect=_list)
    with contextlib.suppress(KeyboardInterrupt):
        _close(world, record)

    assert calls == ["suspend", "resume"]


def test_one_process_below_that_fails_to_die_does_not_spare_the_others(mocker, world, settings_dir):
    """#610: psutil can raise a plain ``OSError`` on Windows."""
    record = _record(settings_dir, world, "worker")
    first, second = mocker.Mock(pid=2), mocker.Mock(pid=3)
    first.kill.side_effect = OSError("failed")
    for child in (first, second):
        child.is_running.return_value = False
    mocker.patch.object(leftovers, "processes_below", return_value=[first, second])

    assert _close(world, record) == []

    second.kill.assert_called_once_with()
