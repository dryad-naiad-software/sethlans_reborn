# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The tray's Restart Worker and the front door through the whole loop (FR-CR-6, FR-CR-8, #540):
``machine_loop.run_loop`` with fake child processes, a fake Caddy supervisor and a fake clock
(``_crash_world.World``).
"""
from __future__ import annotations

import os

from launcher import component_state as cs
from launcher import supervision
from shared.tray import ipc as tray_writer
from tests.unit.launcher._marker_helpers import SECRET


def test_restart_worker_from_the_tray_restarts_only_the_worker(world, monkeypatch):
    """FR-CR-8: the tray writes its own Restart Worker marker; the launcher reads it and restarts the
    worker alone: the old one is stopped, one fresh one starts, and the manager and Caddy are untouched."""
    monkeypatch.setenv(tray_writer.ENV_SECRET, SECRET)
    w = world("manager_worker")
    w.real_markers = True
    w.ctx.tray_pid_override = os.getpid()
    untouched = []

    def on_tick(world_):
        if world_.tick == 4:
            tray_writer.request_restart_worker(world_.ctx.settings_dir)
        if world_.tick == 30:
            untouched.append(world_.spawned["manager"][0].terminated)
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    assert len(w.spawned["worker"]) == 2 and w.spawned["worker"][0].terminated
    assert len(w.spawned["manager"]) == 1 and untouched == [False]
    assert w.start_caddy.call_count == 1  # the one at STARTING


def _front_door_world(world, mode="manager"):
    """A world whose Caddy is a registered fake supervisor that every start replaces; the time of each
    start is kept in ``caddy_starts``."""
    w = world(mode)
    w.caddy_starts = []
    w.supervisors = []

    def start(port):
        w.caddy_starts.append(w.now)
        if w.start_error:
            raise OSError("port in use")
        w._start_caddy(port)
        w.supervisors.append(supervision.get_caddy_supervisor())
    w.start_error = False
    w.start_caddy.side_effect = start
    return w


def test_a_caddy_that_gave_up_is_replaced_by_a_fresh_supervisor(world):
    """FR-CR-6, #540: the supervisor's error_event is read each pass; set, the front door restarts after
    the 5 s back-off with a new supervisor, and the manager is not touched."""
    w = _front_door_world(world)
    untouched = []

    def on_tick(world_):
        if world_.tick == 2:
            world_.supervisors[0].error_event.set()
        if world_.tick == 40:
            untouched.append(world_.spawned["manager"][0].terminated)
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    assert len(w.supervisors) == 2 and supervision.get_caddy_supervisor() is None  # stopped at the quit
    assert w.caddy_starts[1] - w.caddy_starts[0] == 1.0 + 5.0  # seen at tick 2 (1 s), due 5 s later
    assert len(w.spawned["manager"]) == 1 and untouched == [False]


def test_a_front_door_start_error_is_a_counted_stop_with_a_longer_back_off(world):
    """FR-CR-5, FR-CR-6, #540: Caddy that will not start is retried after 10 s, not at once, and the
    loop keeps running."""
    w = _front_door_world(world)

    def on_tick(world_):
        if world_.tick == 1:
            world_.start_error = True  # every start after the one at STARTING fails
        if world_.tick == 2:
            world_.supervisors[0].error_event.set()
        if world_.tick == 120:
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    first, second, third = w.caddy_starts[1:4]
    assert (second - first, third - second) == (10.0, 20.0)
    assert len(w.spawned["manager"]) == 1


def test_after_quit_manager_the_front_door_is_stopped_and_stays_so(world):
    """FR-CR-6, FR-CR-8: Quit Manager with a worker running stops Caddy with the manager; the front door
    is STOPPED and nothing starts it again."""
    w = _front_door_world(world, "manager_worker")
    w.markers[8] = ("manager", None, None, None)

    def on_tick(world_):
        if world_.tick == 100:
            world_.quit()
    w.on_tick = on_tick

    assert w.run() == 0

    assert len(w.caddy_starts) == 1 and w.ctx.states.get("front_door").state == cs.STOPPED
