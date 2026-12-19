# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.front_door` (the manager's Caddy while RUNNING; FR-CR-6, FR-CR-8, #540)."""

from __future__ import annotations

import threading

import pytest

from launcher import component_state as cs
from launcher import front_door
from tests.unit.launcher._loop_fakes import make_ctx

NOW = 1000.0


class FakeSupervisor:
    def __init__(self):
        self.error_event = threading.Event()


@pytest.fixture
def caddy(mocker):
    """Caddy as the front door sees it: one registered supervisor, replaced by every start."""
    m = mocker.MagicMock()
    m.supervisor = FakeSupervisor()
    m.calls = []
    m.timeouts = []
    m.start_error = None
    m.quit = None

    def stop(timeout=5.0):
        m.timeouts.append(timeout)
        m.calls.append("stop")
        m.supervisor = None

    def start(port):
        m.calls.append(("start", port))
        if m.start_error is not None:
            raise m.start_error
        m.supervisor = FakeSupervisor()

    mocker.patch.object(front_door.supervision, "get_caddy_supervisor", side_effect=lambda: m.supervisor)
    mocker.patch.object(front_door.supervision, "quit_target", side_effect=lambda: m.quit)
    mocker.patch.object(front_door.caddy_wiring, "stop_caddy", side_effect=stop)
    mocker.patch.object(front_door.caddy_wiring, "start_or_retarget", side_effect=start)
    return m


def _ctx(tmp_path, mode="manager"):
    ctx = make_ctx(tmp_path, mode=mode, port=8080)
    ctx.states.reset(mode, manager_up=True, worker_up=False)
    return ctx


def _door(ctx):
    return ctx.states.get("front_door")


def test_the_fifth_stop_pauses_the_front_door_and_the_tray_reason_shows_it(caddy, tmp_path):
    """FR-CR-5, FR-CR-6: five stops within 10 minutes pause it; the reason is the tray's current one."""
    ctx = _ctx(tmp_path)
    caddy.supervisor.error_event.set()
    caddy.start_error = OSError("no")
    now = NOW
    for _ in range(5):
        front_door.step(ctx, now)
        now += 60.0

    assert _door(ctx).state == cs.PAUSED
    assert ctx.states.current_reason() == "The front door kept stopping; restarts are paused"


@pytest.mark.parametrize("manager_state", sorted(front_door.MANAGER_NOT_RUNNING))
def test_the_front_door_is_left_alone_while_the_manager_is_not_running(caddy, tmp_path, manager_state):
    """FR-CR-6: no front-door stop or restart while the manager is PAUSED, NOT_RESTARTABLE or STOPPED."""
    ctx = _ctx(tmp_path)
    ctx.states.enter("manager", cs.Target(manager_state, reason="r"))
    caddy.supervisor.error_event.set()
    front_door.step(ctx, NOW)
    ctx.states.enter("front_door", cs.Target(cs.PENDING, due=NOW))
    front_door.step(ctx, NOW + 1)

    assert caddy.calls == [] and _door(ctx).state == cs.PENDING


def test_no_start_while_a_quit_is_pending(caddy, tmp_path):
    """FR-CR-2, FR-CR-6: the quit target is read again just before the start."""
    ctx = _ctx(tmp_path)
    ctx.states.enter("front_door", cs.Target(cs.PENDING, due=NOW))
    caddy.quit = "all"
    front_door.step(ctx, NOW)

    assert caddy.calls == [] and _door(ctx).state == cs.PENDING


@pytest.mark.parametrize("state", [cs.PAUSED, cs.STOPPED])
def test_restart_manager_brings_back_a_front_door_that_is_not_alive(caddy, tmp_path, state):
    """FR-CR-8: Restart Manager clears PAUSED or STOPPED and starts Caddy on the next pass, with the
    stop list starting over; an ALIVE front door is left alone."""
    ctx = _ctx(tmp_path)
    ctx.states.record_stops("front_door", (1.0, 2.0, 3.0, 4.0))
    ctx.states.enter("front_door", cs.Target(state, reason="x"))

    front_door.restart(ctx, NOW)
    front_door.step(ctx, NOW)

    assert (_door(ctx).state, _door(ctx).stop_times, caddy.calls) == (cs.ALIVE, [], ["stop", ("start", 8080)])
    caddy.calls.clear()
    front_door.restart(ctx, NOW)
    front_door.step(ctx, NOW)
    assert caddy.calls == []


def test_a_mode_without_a_manager_has_no_front_door(caddy, tmp_path):
    """FR-CR-1: worker mode has no front door; every entry point does nothing."""
    ctx = _ctx(tmp_path, mode="worker")
    front_door.step(ctx, NOW)
    front_door.restart(ctx, NOW)
    front_door.quit_manager(ctx)

    assert caddy.calls == []


def test_a_caddy_that_gave_up_while_the_manager_was_paused_comes_back_with_restart_manager(caddy, tmp_path):
    """FR-CR-6, FR-CR-8, #540: Caddy gives up while the manager is PAUSED (nothing is done then); Restart
    Manager sees the front door as not alive and starts a fresh Caddy, stopping the old one with the short
    timeout."""
    ctx = _ctx(tmp_path)
    ctx.states.enter("manager", cs.Target(cs.PAUSED, reason="p"))
    caddy.supervisor.error_event.set()
    front_door.step(ctx, NOW)
    assert (_door(ctx).state, caddy.calls) == (cs.ALIVE, [])

    ctx.states.enter("manager", cs.Target(cs.PENDING, due=NOW))  # Restart Manager restarts the manager first
    front_door.restart(ctx, NOW)
    front_door.step(ctx, NOW)

    assert (_door(ctx).state, caddy.calls, caddy.timeouts) == (cs.ALIVE, ["stop", ("start", 8080)], [1.0])


def test_an_alive_front_door_with_no_supervisor_is_an_unexpected_stop_logged_as_an_error(caddy, tmp_path, caplog):
    """FR-CR-6: a front door marked ALIVE whose supervisor is missing is a stop, logged as an error."""
    ctx = _ctx(tmp_path)
    caddy.supervisor = None
    front_door.step(ctx, NOW)

    assert _door(ctx).state == cs.PENDING
    assert any(r.levelname == "ERROR" for r in caplog.records)
