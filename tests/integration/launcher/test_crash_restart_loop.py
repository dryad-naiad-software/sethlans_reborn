# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Crash restart through the whole loop (FR-CR-2 to FR-CR-8): ``machine_loop.run_loop`` with fake child
processes and a fake clock (``_crash_world.World``).
"""
from __future__ import annotations

import itertools

import pytest

from launcher import health_probe
from launcher import loop_decisions as ld
from tests.integration.launcher._crash_world import START, TICK

PAUSED_REASON = "The worker kept stopping; restarts are paused"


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


def _tick_of(seconds):
    return int(seconds / TICK)


def test_a_worker_that_never_answers_again_is_paused_and_restart_worker_starts_afresh(world, mocker):
    """#696, FR-CR-5, FR-CR-8: the worker crashes and no later start ever answers. Each is stopped after 180 s,
    so the five stops span more than ten minutes; still the fifth pauses, with one notice for the tray and
    the manager untouched. Restart Worker starts it again with an empty stop list."""
    w = world("manager_worker")
    mocker.patch.object(health_probe, "probe_health_once", return_value=False)
    restart, end = _tick_of(1500), _tick_of(1510)
    w.markers[restart] = (None, None, None, "worker")
    at_restart = []

    def on_tick(world_):
        if world_.tick == 2:
            world_.spawned["worker"][0].end(1)
        if world_.tick == restart:
            at_restart.extend([world_.ctx.states.get("worker").state, len(world_.spawned["worker"])])
        if world_.tick == end:
            at_restart.append(list(world_.ctx.states.get("worker").stop_times))
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    assert at_restart == ["PAUSED", 5, []]
    assert len(w.spawned["worker"]) == 6 and len(w.spawned["manager"]) == 1
    assert w.reasons("RUNNING").count(PAUSED_REASON) == 1 and "FAILED" not in w.states()


def test_a_worker_that_came_up_in_between_keeps_the_ten_minute_limit(world, mocker):
    """#696, FR-CR-5: a crash and three starts that do not answer, then one that does and runs for more than
    ten minutes: its next stop is the first again (a wait of 5 s), not the fifth."""
    w = world("manager_worker")
    mocker.patch.object(health_probe, "probe_health_once", side_effect=lambda url: len(w.spawned["worker"]) == 5)
    crash_again, end = _tick_of(1500), _tick_of(1510)

    def on_tick(world_):
        if world_.tick in (2, crash_again):
            world_.spawned["worker"][-1].end(1)
        if world_.tick == end:
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    assert w.spawn_times["worker"][5:] == [START + 1505.0]
    assert PAUSED_REASON not in w.reasons("RUNNING")


@pytest.mark.parametrize("target", ["all", "manager"])
def test_a_quit_while_a_restart_waits_starts_nothing(world, target):
    """FR-CR-2, FR-CR-8: Quit (or Quit Manager, for the manager) during PENDING cancels the start:
    nothing is spawned however long the loop goes on. Quit stops at once; Quit Manager leaves the
    worker running and the launcher in RUNNING."""
    w = world("manager_worker")
    crashed = "manager" if target == "manager" else "worker"
    w.markers[8] = (target, None, None, None)  # the crash is seen at tick 2, its restart is due at tick 12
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


@pytest.mark.parametrize("marker", [(None, None, "manager", None), (None, None, None, "worker")],
                         ids=["restart-manager", "restart-worker"])
def test_restart_from_failed_starts_everything_again_with_a_clean_slate(world, marker):
    """FR-CR-8, FR-CR-2: either Restart marker in FAILED (Restart Manager's or Restart Worker's, taken as
    all) runs STARTING again; the stop list is forgotten, so the new worker starts RUNNING with no reason."""
    w = world("worker")
    restarted = []

    def on_tick(world_):
        if not restarted and world_.states()[-1:] == ["FAILED"]:
            restarted.append(world_.tick)
            world_.markers[world_.tick + 1] = marker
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
