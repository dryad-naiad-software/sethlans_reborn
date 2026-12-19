# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Crash restart through the whole loop (FR-CR-2 to FR-CR-8): ``machine_loop.run_loop`` with the real
``starting``, ``running``, ``running_children`` and ``failed``, fake child processes and a fake clock.

Only what lies outside the launcher is replaced: the two child programs (a :class:`FakeProc` each, spawned
on request), the health probe, Caddy, the tray's markers and the state file the tray reads. Time is a
number the loop's own wait advances by half a second per pass, so a run of minutes takes milliseconds
and nothing sleeps. A script runs at the end of each pass (``World.on_tick``) and plays the part of the
outside world: a child crashing, a tray click.
"""
from __future__ import annotations

import itertools

import pytest

from launcher import caddy_wiring, components, health_probe, machine_loop, setup_state, supervision
from launcher import loop_decisions as ld
from launcher.loop_context import LoopContext
from shared import settings_file
from tests.unit.launcher._loop_fakes import FakeProc, make_ctx

PAUSED_REASON = "The worker kept stopping; restarts are paused"
START = 1000.0
TICK = 0.5


class World:
    """The fake outside world of one loop run (module doc)."""

    def __init__(self, mocker, tmp_path, mode):
        self.mode = mode
        self.now = START
        self.tick = 0
        self.spawned = {"manager": [], "worker": []}
        self.spawn_times = {"manager": [], "worker": []}
        self.written = []  # (state, reason) for the tray, in order
        self.markers = {}  # tick -> (quit, reset, restart) read on that pass
        self.on_tick = lambda world: None
        self.worker_obeys = True
        self.setup_calls = []
        self.stop_caddy = mocker.patch.object(caddy_wiring, "stop_caddy")
        mocker.patch.object(caddy_wiring, "configured_public_port", return_value=8080)
        mocker.patch.object(caddy_wiring, "start_or_retarget")
        mocker.patch.object(caddy_wiring, "loopback_ports", return_value=(1, 8090, 8088))
        mocker.patch.object(health_probe, "probe_health_once", return_value=True)
        mocker.patch.object(health_probe, "wait_for_health", return_value=True)
        mocker.patch.object(settings_file, "setup_finished", return_value=mode)
        mocker.patch.object(setup_state, "write_launcher_state",
                            side_effect=lambda state, port=None, reason=None: self.written.append((state, reason)))
        mocker.patch.object(setup_state, "delete_token")
        mocker.patch.object(setup_state, "clear_last_failure")
        mocker.patch.object(components, "start_manager", side_effect=lambda log: self._spawn("manager", True))
        mocker.patch.object(components, "start_worker", side_effect=lambda log: self._spawn("worker", self.worker_obeys))
        mocker.patch.object(supervision, "wait_or_quit", side_effect=self._wait)
        mocker.patch.object(LoopContext, "consume_markers", lambda ctx: self.markers.pop(self.tick, (None, None, None)))
        self.ctx = make_ctx(tmp_path, clock=lambda: self.now, no_browser=True)

    def _spawn(self, name, obeys):
        proc = FakeProc(pid=100 * len(self.spawned["worker"] + self.spawned["manager"]) + 1, obeys=obeys)
        self.spawned[name].append(proc)
        self.spawn_times[name].append(self.now)
        return proc

    def _wait(self, timeout):
        self.now += timeout
        self.tick += 1
        self.on_tick(self)
        return supervision.quit_requested()

    def states(self):
        return [state for state, _ in self.written]

    def reasons(self, state):
        return [reason for s, reason in self.written if s == state]

    def quit(self):
        supervision.request_quit(supervision.QUIT_ALL)

    def setup(self, ctx, decision):
        """The SETUP step: record what the loop hands over, then end the run."""
        self.setup_calls.append((self.tick, ctx.manager, ctx.worker, decision))
        self.quit()
        return decision

    def run(self) -> int:
        return machine_loop.run_loop(self.ctx, self.setup)


@pytest.fixture(autouse=True)
def _clean_quit_state():
    supervision._reset_quit_requested_for_tests()
    yield
    supervision._reset_quit_requested_for_tests()


@pytest.fixture
def world(mocker, tmp_path):
    return lambda mode: World(mocker, tmp_path, mode)


def _crash_every_new_worker(world):
    for proc in world.spawned["worker"]:
        if proc.poll() is None:
            proc.end(1)


def test_a_worker_crash_is_restarted_after_five_seconds(world):
    """FR-CR-2, FR-CR-3, FR-CR-5: the worker dies; five seconds later (on the loop's clock) one fresh
    worker is started, and nothing is written about it once it answers."""
    w = world("manager_worker")

    def on_tick(world_):
        if world_.tick == 2:
            world_.spawned["worker"][0].end(1)
        if world_.tick == 30:
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    assert w.spawn_times["worker"] == [START, START + 1.0 + 5.0]  # the crash was seen at tick 2 (1 s)
    assert len(w.spawned["manager"]) == 1
    assert w.reasons("RUNNING")[-1] is None
    assert any(reason and "restarting in 5 s" in reason for reason in w.reasons("RUNNING"))


def _crash_workers_until_paused(w, after):
    def on_tick(world_):
        _crash_every_new_worker(world_)
        after(world_)
    w.on_tick = on_tick


def test_five_stops_pause_the_worker_and_in_worker_mode_end_in_failed_with_every_child_stopped(world):
    """FR-CR-5, FR-CR-7: the fifth unexpected stop within 10 minutes pauses (after waits of 5, 10, 20 and
    40 s); in worker mode nothing is left, so the loop goes to FAILED with that reason, directly (no
    RUNNING note for it), after every child is stopped and Caddy is closed."""
    w = world("worker")
    _crash_workers_until_paused(w, lambda world_: world_.quit() if world_.states()[-1:] == ["FAILED"] else None)

    assert w.run() == 0

    assert w.spawn_times["worker"] == [1000.0, 1005.5, 1016.0, 1036.5, 1077.0]
    assert w.written[-2:] == [("FAILED", PAUSED_REASON), ("STOPPING", None)]
    assert PAUSED_REASON not in w.reasons("RUNNING")
    assert all(proc.poll() is not None for proc in w.spawned["worker"])
    assert (w.ctx.worker, w.ctx.manager) == (None, None)
    w.stop_caddy.assert_called()


def test_a_paused_worker_keeps_manager_worker_running_and_is_noted_once(world):
    """FR-CR-5, FR-CR-7: in manager_worker the manager keeps the machine in RUNNING; the pause is
    written once (the tray notifies on a change) and the manager is not touched until the quit."""
    w = world("manager_worker")
    manager_touched = []

    def after(world_):
        if world_.tick == 400:
            manager_touched.append(world_.spawned["manager"][0].terminated)
            world_.quit()
    _crash_workers_until_paused(w, after)

    assert w.run() == 0

    assert len(w.spawned["worker"]) == 5 and len(w.spawned["manager"]) == 1
    assert "FAILED" not in w.states() and manager_touched == [False]
    assert w.reasons("RUNNING").count(PAUSED_REASON) == 1
    assert w.written[-1] == ("STOPPING", None)


@pytest.mark.parametrize("target", ["all", "manager"])
def test_a_quit_while_a_restart_waits_starts_nothing(world, target):
    """FR-CR-2, FR-CR-8: Quit (or Quit Manager, for the manager) during PENDING cancels the start:
    nothing is spawned however long the loop goes on. Quit stops at once; Quit Manager leaves the
    worker running and the launcher in RUNNING."""
    w = world("manager_worker")
    crashed = "manager" if target == "manager" else "worker"
    w.markers[8] = (target, None, None)  # the crash is seen at tick 2, its restart is due at tick 12
    worker_stopped = []

    def on_tick(world_):
        if world_.tick == 2:
            world_.spawned[crashed][0].end(1)
        if world_.tick == 200:
            worker_stopped.append(world_.spawned["worker"][0].terminated)
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    assert len(w.spawned[crashed]) == 1
    if target == "all":
        assert w.tick == 8
    else:
        assert w.tick == 200 and worker_stopped == [False] and "FAILED" not in w.states()


def test_restart_from_failed_starts_everything_again_with_a_clean_slate(world):
    """FR-CR-8, FR-CR-2: a Restart marker in FAILED (here the manager's, taken as all) runs STARTING
    again; the stop list is forgotten, so the new worker starts RUNNING with no reason."""
    w = world("worker")
    restarted = []

    def on_tick(world_):
        if not restarted and world_.states()[-1:] == ["FAILED"]:
            restarted.append(world_.tick)
            world_.markers[world_.tick + 1] = (None, None, "manager")
        elif restarted and world_.states()[-1:] == ["RUNNING"]:
            world_.quit()
        elif not restarted:
            _crash_every_new_worker(world_)
    w.on_tick = on_tick

    assert w.run() == 0

    assert [state for state, _ in itertools.groupby(w.states())] == [
        "STARTING", "RUNNING", "FAILED", "STARTING", "RUNNING", "STOPPING"]
    assert len(w.spawned["worker"]) == 6 and w.written[-2] == ("RUNNING", None)
    assert w.ctx.states.get("worker").stop_times == []


def test_manager_exit_12_waits_for_the_children_before_setup(world):
    """FR-CR-4: the manager ends with 12 (no usable admin); the worker is asked to stop but takes
    until tick 6, nothing is started meanwhile, and SETUP is entered only then, with a fresh token."""
    w = world("manager_worker")
    w.worker_obeys = False

    def on_tick(world_):
        if world_.tick == 2:
            world_.spawned["manager"][0].end(12)
        if world_.tick == 6:
            world_.spawned["worker"][0].end(1)
    w.on_tick = on_tick

    assert w.run() == 0

    (tick, manager, worker, decision), = w.setup_calls
    assert tick == 6 and (manager, worker) == (None, None)
    assert w.spawned["worker"][0].terminated and len(w.spawned["worker"]) == 1 and len(w.spawned["manager"]) == 1
    assert decision.state == ld.SETUP and decision.token == ld.TOKEN_FRESH and decision.last_failure
