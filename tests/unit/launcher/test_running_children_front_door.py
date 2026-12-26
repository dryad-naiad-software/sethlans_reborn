# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the manager's front door inside :mod:`launcher.running_children` (issue #420).

Caddy runs only while the manager is ALIVE, and the manager becomes ALIVE only once its own
process holds the listener on its public port.
"""

from __future__ import annotations

import pytest

from launcher import component_state as cs
from launcher import front_door
from launcher import running_children as rc
from tests.unit.launcher.test_running_children import _ctx

REAL_FRONT_DOOR_STEP = front_door.step  # the parts fixture replaces it by a mock


def test_the_manager_is_probed_only_once_its_own_listener_is_up(parts, tmp_path):
    """#420: STARTING to ALIVE needs the manager's own process on its public port (one non-blocking
    check a pass); a program that took the port and answers 200 never makes the manager ALIVE."""
    ctx = _ctx(parts, tmp_path)
    ctx.states.begin_start("manager", parts.clock.now)
    parts.probe.return_value = True
    parts.listening.return_value = False

    rc.step(ctx)
    assert ctx.states.get("manager").state == cs.STARTING and parts.probe.call_count == 0

    parts.listening.return_value = True
    rc.step(ctx)

    assert ctx.states.get("manager").state == cs.ALIVE
    parts.listening.assert_called_with(ctx.manager.pid, 8090)


@pytest.fixture
def real_front_door(parts, mocker):
    """The real front door with a fake Caddy; ``calls`` lists its stops and starts in order."""
    calls = []
    caddy = {"up": object()}
    parts_step = rc.front_door.step
    parts_step.side_effect = REAL_FRONT_DOOR_STEP
    mocker.patch.object(front_door.supervision, "get_caddy_supervisor", side_effect=lambda: caddy["up"])
    mocker.patch.object(front_door.supervision, "quit_requested", return_value=False)
    mocker.patch.object(front_door.caddy_wiring, "stop_caddy",
                        side_effect=lambda timeout=5.0: calls.append("stop") or caddy.update(up=None))
    mocker.patch.object(front_door.caddy_wiring, "start_or_retarget",
                        side_effect=lambda port: calls.append("start") or caddy.update(up=object()))
    return calls


def test_a_crashed_manager_restarts_with_caddy_down_until_its_own_listener_is_up(parts, real_front_door, tmp_path):
    """#420: crash restart. Caddy stops with the manager and starts again only after the new manager
    holds its listener and answers."""
    ctx = _ctx(parts, tmp_path, mode="manager")
    ctx.manager.end(1)
    rc.step(ctx)
    assert real_front_door == ["stop"] and ctx.states.get("manager").state == cs.PENDING

    parts.clock.now += 60.0
    parts.listening.return_value = False
    rc.step(ctx)  # the new manager is spawned
    rc.step(ctx)
    assert ctx.states.get("manager").state == cs.STARTING and real_front_door == ["stop"]

    parts.listening.return_value = True
    parts.probe.return_value = True
    rc.step(ctx)

    assert real_front_door == ["stop", "stop", "start"] and ctx.states.get("front_door").state == cs.ALIVE


def test_restart_manager_stops_caddy_until_the_new_manager_listens(parts, real_front_door, tmp_path):
    """#420: the tray's Restart manager: Caddy goes down with the manager and waits for the listener."""
    ctx = _ctx(parts, tmp_path, mode="manager")
    old = ctx.manager

    rc.restart(ctx, "manager", parts.clock.now)
    rc.step(ctx)
    assert old.terminated and real_front_door == ["stop"]
    old.end(0)
    parts.listening.return_value = False
    rc.step(ctx)
    rc.step(ctx)
    assert ctx.states.get("manager").state == cs.STARTING and real_front_door == ["stop"]


def test_a_paused_manager_leaves_caddy_stopped_in_manager_worker_mode(parts, real_front_door, tmp_path):
    """#420: a manager that kept stopping (PAUSED) has no Caddy while the worker runs on."""
    ctx = _ctx(parts, tmp_path)
    ctx.states.enter("manager", cs.Target(cs.PAUSED, reason="The manager kept stopping; restarts are paused"))
    ctx.manager = None

    rc.step(ctx)
    rc.step(ctx)

    assert real_front_door == ["stop"] and ctx.states.get("front_door").state == cs.PENDING


def test_exit_12_stops_caddy_while_the_worker_is_still_stopping(parts, real_front_door, tmp_path):
    """#420: a manager that ended with 12 (no usable admin) has no Caddy even while the worker
    finishes stopping and no decision to leave RUNNING is made yet."""
    ctx = _ctx(parts, tmp_path)
    ctx.worker.obeys = False
    ctx.manager.end(12)

    decision = rc.step(ctx)

    assert decision is None and ctx.worker is not None
    assert real_front_door == ["stop"]
    assert ctx.states.get("front_door").state == cs.PENDING
