# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""How the launcher stops everything inside the time a Windows session's end leaves (issue #690)."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from launcher import (
    broadcaster_supervisor, caddy_wiring, cascade, child_stop, front_door, loop_context, machine_loop, quit_state,
    run_launcher, running, running_children, supervision,
)
from launcher import loop_decisions as ld
from launcher.health_probe import QuitRequested
from launcher.tray_ipc import MARKER_QUIT
from shared import polled_wait
from shared.caddy_supervisor import supervisor as caddy_supervisor
from tests.unit.launcher._loop_fakes import make_ctx
from tests.unit.launcher._marker_helpers import write_marker
from tests.unit.launcher._session_clock import ClockedProc, SessionClock

START = 1000.0
ALLOWED = 4.5
LAST_MOMENT = pytest.approx(START + ALLOWED - quit_state.SESSION_MARGIN_SECONDS)


@pytest.fixture
def clock(monkeypatch):
    clock = SessionClock()
    for module in (quit_state, polled_wait, cascade, caddy_supervisor, broadcaster_supervisor):
        monkeypatch.setattr(module, "time", clock)
    supervision._reset_for_tests()
    yield clock
    supervision._reset_for_tests()


@pytest.fixture
def events():
    return []


@pytest.fixture
def make(clock, events, mocker):
    """``make(name, stops_after)``: a child by the clock; the worker is marked as the launcher marks it."""
    mocker.patch.object(child_stop, "kill_tree", side_effect=lambda proc: proc.kill())

    def build(name, stops_after=None):
        proc = ClockedProc(clock, name, events, stops_after)
        if name == "worker":
            child_stop.mark_worker(proc, None)
        return proc
    return build


def _session_ends(clock):
    quit_state.request_session_end(clock.now + ALLOWED)


def _done(events):
    return [(what, name) for what, name, _when in events]


def test_the_end_of_the_session_is_a_full_quit_that_nothing_clears(clock):
    """#690: the deadline comes with the target; the first one stands, and no later quit replaces it."""
    quit_state.request_quit(quit_state.QUIT_MANAGER)
    _session_ends(clock)
    quit_state.request_session_end(clock.now + 60)
    quit_state.request_quit(quit_state.QUIT_MANAGER)

    assert quit_state.clear_manager_quit() is False
    assert quit_state.quit_target() == quit_state.QUIT_ALL and quit_state.wait_or_quit(0)
    assert quit_state.not_after(clock.now + 30) == LAST_MOMENT
    assert quit_state.not_after(clock.now + 1) == clock.now + 1


def test_a_worker_that_stops_in_time_leaves_the_rest_its_turn(clock, events, make):
    """#690: the order stays worker, manager, tray; a child other than the worker is still killed at the limit."""
    _session_ends(clock)

    cascade.cascade_quit(make("worker", 2.0), make("manager"), make("tray", 0.0))

    assert _done(events) == [("ask", "worker"), ("ask", "manager"), ("kill", "manager"), ("ask", "tray")]
    assert events[2][2] == LAST_MOMENT


@pytest.mark.parametrize("stop", [
    machine_loop.stop_all, lambda ctx: running_children.restart_all(ctx, "manager_worker"),
], ids=["tray-quit", "restart-all"])
def test_a_session_that_ends_during_another_stop_cuts_it_short(clock, events, make, mocker, tmp_path, stop):
    """#690: 10 s into the worker's 30 s; at the limit the worker is not killed, nor is anything else."""
    mocker.patch.object(machine_loop, "setup_state")
    clock.at(START + 10, lambda: _session_ends(clock))
    ctx = make_ctx(tmp_path, worker=make("worker"), manager=make("manager"), tray=make("tray"))

    stop(ctx)

    assert _done(events) == [("ask", "worker")]
    assert START + 10 + ALLOWED - 0.2 <= clock.now <= START + 10 + ALLOWED


def test_a_session_that_ends_during_quit_manager_stops_everything(clock, mocker, tmp_path):
    """#690: the pending Quit Manager must not swallow it."""
    ctx = make_ctx(tmp_path, mode="manager_worker")
    mocker.patch.object(ctx.states, "worker_remains", return_value=True)
    mocker.patch.object(running_children, "stop_component")
    mocker.patch.object(front_door, "quit_manager", side_effect=lambda _ctx: _session_ends(clock))
    quit_state.request_quit(quit_state.QUIT_MANAGER)

    with pytest.raises(QuitRequested):
        running._handle_quit(ctx)


def test_what_is_left_to_windows_is_not_killed_on_the_way_out(clock, events, make):
    """#690: the worker may be handing its job back through Caddy, so Caddy and the tray stay up too."""
    caddy = MagicMock()
    supervision.set_caddy_supervisor(caddy)
    _session_ends(clock)
    worker, tray = make("worker"), make("tray")

    assert loop_context.end_process(worker, 30.0) is None
    caddy_wiring.stop_caddy()
    supervision.shutdown_supervisors()
    run_launcher._teardown_tray(tray)

    assert _done(events) == [("ask", "worker")] and clock.now == LAST_MOMENT
    caddy.stop.assert_not_called()


def test_ending_another_child_keeps_to_the_time_and_kills_it(clock, events, make):
    """#690: setup mode or a starting manager that ignores the request, with a 30 s grace of its own."""
    _session_ends(clock)

    assert loop_context.end_process(make("setup"), 30.0) == -9

    assert _done(events) == [("ask", "setup"), ("kill", "setup")] and events[1][2] == LAST_MOMENT


def test_a_worker_whose_own_grace_is_over_is_still_killed(clock, events, make, mocker):
    """#690: only the end of the session's time spares it, not the session's end alone."""
    mocker.patch.object(cascade, "WORKER_GRACE_SECONDS", 1.0)
    _session_ends(clock)

    cascade.cascade_quit(make("worker"), None, None)

    assert events[-1][:2] == ("kill", "worker") and events[-1][2] == pytest.approx(START + 1.0)


class _HungThread:
    def __init__(self, clock):
        self.clock = clock

    def stop(self):
        pass

    def join(self, timeout=None):
        self.clock.wait(timeout)

    def is_alive(self):
        return True


def _stop_a_hung_caddy(clock, make, mocker):
    supervisor = caddy_supervisor.CaddySupervisor(
        binary_path="caddy", caddyfile_path="Caddyfile", caddyfile_renderer=str, template_kwargs={},
        caddyfile_path_env="NONE", env_overlay_mapping={})
    supervisor._process, supervisor._watchdog_thread = make("caddy"), _HungThread(clock)
    mocker.patch.object(caddy_supervisor._proc, "signal_graceful_stop")
    mocker.patch.object(caddy_supervisor._proc, "force_kill")  # and the kill does not help
    supervision.set_caddy_supervisor(supervisor)
    caddy_wiring.stop_caddy(timeout=30.0)


def _stop_a_hung_broadcaster(clock, make, mocker):
    supervisor = broadcaster_supervisor.BroadcasterSupervisor()
    supervisor._broadcaster = _HungThread(clock)
    supervisor.stop(join_timeout=30.0)


@pytest.mark.parametrize("stop", [_stop_a_hung_caddy, _stop_a_hung_broadcaster])
def test_caddy_and_the_broadcaster_keep_to_the_time_too(clock, make, mocker, stop):
    """#690: also when the session ends while they are being stopped, and after a kill that does not help."""
    clock.at(START + 1, lambda: _session_ends(clock))

    stop(clock, make, mocker)

    assert START + 1 + ALLOWED - 0.2 <= clock.now <= START + 1 + ALLOWED


@pytest.mark.parametrize("session, order", [(True, ["ask worker", "state", "cascade"]), (False, ["state", "cascade"])])
def test_the_worker_is_asked_before_the_state_is_written(clock, mocker, tmp_path, session, order):
    """#690: that write can be retried for a second; the worker is not asked twice."""
    seen = []
    state = mocker.patch.object(machine_loop, "setup_state")
    state.write_launcher_state.side_effect = lambda *_a: seen.append("state")
    parts = mocker.patch.object(machine_loop, "cascade")
    parts.ask.side_effect = lambda _proc, label: seen.append(f"ask {label}")
    parts.cascade_quit.side_effect = lambda *_a, **_k: seen.append("cascade")
    if session:
        _session_ends(clock)

    machine_loop.stop_all(make_ctx(tmp_path, worker=object()))

    assert seen == order
    assert parts.cascade_quit.call_args.kwargs["worker_asked"] is session


def test_a_tray_quit_not_read_yet_is_no_second_quit(clock, events, make, mocker, tmp_path):
    """#690: clicked just before the session ended; the worker keeps its time to hand the job back."""
    mocker.patch.object(machine_loop, "setup_state")
    write_marker(tmp_path / MARKER_QUIT, target="all")
    _session_ends(clock)

    machine_loop.stop_all(make_ctx(tmp_path, worker=make("worker", 2.0)))

    assert _done(events) == [("ask", "worker")]


def test_the_log_says_that_the_session_ends(clock, mocker, tmp_path, caplog):
    """#690: ``launcher.log`` names the reason of the stop."""
    caplog.set_level(logging.INFO, logger=machine_loop.__name__)
    mocker.patch.object(machine_loop, "setup_state")
    mocker.patch.object(machine_loop, "stop_all")
    mocker.patch.object(machine_loop, "_first_decision", return_value=ld.Decision(ld.STARTING, mode="worker"))
    _session_ends(clock)

    assert machine_loop.run_loop(make_ctx(tmp_path)) == 0

    assert "Windows is ending the session; stopping" in caplog.messages
