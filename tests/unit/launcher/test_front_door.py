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


def test_a_server_host_that_went_away_is_named_in_the_tray_reason(caddy, tmp_path):
    """#706: the front door restarts while the ``[server] host`` address is gone: the reason names the setting."""
    ctx = _ctx(tmp_path)
    caddy.supervisor.error_event.set()
    front_door.step(ctx, NOW)
    caddy.start_error = front_door.PublicHostError("[server] host is 192.0.2.5")

    front_door.step(ctx, NOW + 60.0)

    assert ctx.states.current_reason().startswith("The front door could not start: [server] host is 192.0.2.5; restarting")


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


def test_the_front_door_pause_is_logged_once(caddy, tmp_path, caplog):
    """#684: the pause of the front door is one warning in the log, on the fifth stop."""
    ctx = _ctx(tmp_path)
    caddy.supervisor.error_event.set()
    caddy.start_error = OSError("no")
    for stop in range(6):
        front_door.step(ctx, NOW + 60.0 * stop)

    paused = [r.levelname for r in caplog.records if "restarts are paused" in r.getMessage()]
    assert _door(ctx).state == cs.PAUSED and paused == ["WARNING"]


def test_a_front_door_that_starts_and_gives_up_now_and_then_is_not_paused(caddy, tmp_path):
    """#696, FR-CR-6: a Caddy that started counts as up, so its stops keep the ten-minute limit: one
    every four minutes is started again each time, however many there were."""
    ctx = _ctx(tmp_path)
    for stop in range(8):
        caddy.supervisor.error_event.set()
        front_door.step(ctx, NOW + 240.0 * stop)
        assert _door(ctx).state == cs.PENDING
        front_door.step(ctx, NOW + 240.0 * stop + 60.0)
        assert _door(ctx).state == cs.ALIVE


NOT_ALIVE = [cs.STARTING, cs.PENDING, cs.STOPPING, cs.PAUSED, cs.NOT_RESTARTABLE, cs.STOPPED]


@pytest.mark.parametrize("manager_state", NOT_ALIVE)
def test_caddy_is_stopped_and_not_started_while_the_manager_is_not_alive(caddy, tmp_path, manager_state):
    """#420: a crash restart, Restart Manager (STOPPING, PENDING, STARTING) and a PAUSED or stopped
    manager all leave Caddy stopped, so a program that took the manager's port gets nothing; the
    wait is not a counted stop of the front door."""
    ctx = _ctx(tmp_path)
    ctx.states.enter("manager", cs.Target(manager_state, reason="r"))
    front_door.step(ctx, NOW)
    front_door.step(ctx, NOW + 1)  # a second pass changes nothing and starts nothing

    assert caddy.calls == ["stop"] and caddy.timeouts == [front_door.RESTART_STOP_SECONDS]
    assert (_door(ctx).state, _door(ctx).stop_times) == (cs.PENDING, [])


def test_caddy_starts_only_once_the_manager_is_alive_again(caddy, tmp_path):
    """#420: the manager's STARTING to ALIVE change (which needs its own listener) is what lets Caddy start."""
    ctx = _ctx(tmp_path)
    ctx.states.enter("manager", cs.Target(cs.PENDING, due=NOW))
    front_door.step(ctx, NOW)
    ctx.states.begin_start("manager", NOW)
    front_door.step(ctx, NOW + 1)
    assert caddy.calls == ["stop"]

    ctx.states.mark_alive("manager", NOW)
    front_door.step(ctx, NOW + 2)

    assert caddy.calls == ["stop", "stop", ("start", 8080)] and _door(ctx).state == cs.ALIVE


def test_a_front_door_restart_while_the_manager_is_starting_does_not_start_caddy(caddy, tmp_path):
    """#420: Restart Manager also restarts the front door; it waits for the manager's listener."""
    ctx = _ctx(tmp_path)
    ctx.states.enter("manager", cs.Target(cs.PENDING, due=NOW))
    ctx.states.begin_start("manager", NOW)

    front_door.restart(ctx, NOW)
    front_door.step(ctx, NOW)

    assert ("start", 8080) not in caddy.calls and _door(ctx).state == cs.PENDING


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


def test_a_caddy_that_gave_up_while_the_manager_was_paused_is_replaced_when_it_runs_again(caddy, tmp_path):
    """FR-CR-6, FR-CR-8, #540, #420: a PAUSED manager has no Caddy (it is stopped); when the manager is
    alive again a fresh Caddy starts, the old one stopped with the short timeout."""
    ctx = _ctx(tmp_path)
    ctx.states.enter("manager", cs.Target(cs.PAUSED, reason="p"))
    caddy.supervisor.error_event.set()
    front_door.step(ctx, NOW)
    assert (_door(ctx).state, caddy.calls) == (cs.PENDING, ["stop"])

    ctx.states.enter("manager", cs.Target(cs.PENDING, due=NOW))  # Restart Manager restarts the manager first
    front_door.restart(ctx, NOW)
    ctx.states.begin_start("manager", NOW)
    ctx.states.mark_alive("manager", NOW)
    front_door.step(ctx, NOW)

    assert (_door(ctx).state, caddy.calls) == (cs.ALIVE, ["stop", "stop", ("start", 8080)])


def test_an_alive_front_door_with_no_supervisor_is_an_unexpected_stop_logged_as_an_error(caddy, tmp_path, caplog):
    """FR-CR-6: a front door marked ALIVE whose supervisor is missing is a stop, logged as an error."""
    ctx = _ctx(tmp_path)
    caddy.supervisor = None
    front_door.step(ctx, NOW)

    assert _door(ctx).state == cs.PENDING
    assert any(r.levelname == "ERROR" for r in caplog.records)
