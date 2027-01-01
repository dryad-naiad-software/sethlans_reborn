# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.machine_loop` (FR-LN-1; FR-21;
unexpected errors to ``FAILED``)."""

from __future__ import annotations

import logging
from unittest.mock import call

import pytest

from launcher import loop_decisions as ld
from launcher import machine_loop, supervision
from launcher.health_probe import QuitRequested
from tests.unit.launcher._loop_fakes import FakeProc, broadcasting, make_ctx


@pytest.fixture
def parts(mocker):
    m = mocker.MagicMock()
    m.state = mocker.patch.object(machine_loop, "setup_state")
    m.cascade = mocker.patch.object(machine_loop, "cascade")
    m.stop_caddy = mocker.patch.object(machine_loop.caddy_wiring, "stop_caddy")
    m.markers = mocker.patch("launcher.loop_context.LoopContext.consume_markers", return_value=(None, None, None))
    m.reset = mocker.patch.object(machine_loop.reset_setup, "reset_running")
    m.wait = mocker.patch.object(machine_loop.supervision, "wait_or_quit",
                                 side_effect=lambda timeout: supervision.request_quit())
    return m


@pytest.mark.parametrize("finished, expected, deletes_token", [
    pytest.param(None, ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH), False, id="not-finished-setup-fresh"),
    pytest.param("worker", ld.Decision(ld.STARTING, mode="worker"), True, id="finished-starts-its-mode"),
])
def test_initial_decision(parts, mocker, finished, expected, deletes_token):
    """FR-LN-1, FR-SF-4: the settings file alone decides where the loop starts; a finished
    setup deletes a token file an earlier run left (security review L1)."""
    mocker.patch.object(machine_loop.settings_file, "setup_status", return_value=(finished, None))
    assert machine_loop.initial_decision() == expected
    assert parts.state.delete_token.called is deletes_token


def test_states_follow_each_other_until_a_quit(parts, mocker, tmp_path):
    """FR-LN-1: each state returns the next; a quit stops everything and returns 0
    (issue #163)."""
    mocker.patch.object(machine_loop.settings_file, "setup_status", return_value=(None, None))
    seen = []

    def setup(ctx, decision):
        seen.append(decision.state)
        return ld.Decision(ld.STARTING, mode="manager")

    mocker.patch.object(machine_loop.starting, "start_mode",
                        side_effect=lambda ctx, mode: seen.append(mode) or ld.Decision(ld.RUNNING, mode=mode))
    enter = mocker.patch.object(machine_loop.starting, "enter_running")
    mocker.patch.object(machine_loop.running, "run", side_effect=QuitRequested())
    ctx = make_ctx(tmp_path)

    assert machine_loop.run_loop(ctx, setup) == 0

    assert seen == [ld.SETUP, "manager"]
    enter.assert_called_once_with(ctx, None)
    parts.cascade.cascade_quit.assert_called_once()


@pytest.mark.parametrize(("state", "when"), [
    (ld.SETUP, "during setup"), (ld.STARTING, "while starting"), (ld.RUNNING, "while running"),
])
def test_an_unexpected_step_error_goes_to_failed_with_a_fixed_reason(parts, mocker, tmp_path, caplog, state, when):
    """An unexpected error in a loop step lands in FAILED instead of
    killing the loop: the traceback goes to the log, the worker and the manager (or setup
    mode) stop with the tray left up, after the broadcaster (so the LAN is not told about a
    manager that is stopping), and the tray gets a fixed reason without the error's text
    (FR-LN-6; nothing goes to last_failure). Nothing is retried."""
    error = RuntimeError("password=hunter2 at C:/Users/someone")
    mocker.patch.object(machine_loop, "initial_decision", return_value=ld.Decision(state, mode="manager"))
    step = mocker.MagicMock(side_effect=error)
    mocker.patch.object(machine_loop.starting, "start_mode", step)
    mocker.patch.object(machine_loop.starting, "enter_running")
    mocker.patch.object(machine_loop.running, "run", step)
    order = []
    mocker.patch.object(machine_loop.supervision, "stop_broadcaster", side_effect=lambda d: order.append("broadcaster"))
    parts.cascade.cascade_quit.side_effect = lambda *a, **k: order.append("cascade")
    worker, manager = FakeProc(1), FakeProc(2)
    ctx = make_ctx(tmp_path, worker=worker, manager=manager)

    with caplog.at_level(logging.ERROR, logger=machine_loop.__name__):
        assert machine_loop.run_loop(ctx, setup=step) == 0  # the quit from FAILED

    step.assert_called_once()
    assert order[1:3] == ["broadcaster", "cascade"]  # order[0]: the start's own stop of an old broadcaster (#610)
    assert parts.cascade.cascade_quit.call_args_list[0].args == (worker, manager, None)
    reason = f"An unexpected error stopped Sethlans {when}. Open View Logs for details."
    assert call(ld.FAILED, reason=reason) in parts.state.write_launcher_state.call_args_list
    assert "hunter2" not in repr(parts.state.mock_calls)
    parts.state.write_last_failure.assert_not_called()
    assert any(r.exc_info and r.exc_info[1] is error for r in caplog.records)


def test_an_error_in_failed_itself_is_raised_not_looped(parts, mocker, tmp_path):
    """Only SETUP, STARTING and RUNNING go to FAILED; an error in FAILED is raised
    after STOPPING (FR-6, no orphans), so the loop never goes round on its own failure."""
    mocker.patch.object(machine_loop, "initial_decision", return_value=ld.Decision(ld.FAILED, reason="db down"))
    parts.stop_caddy.side_effect = [RuntimeError("bug"), None]

    with pytest.raises(RuntimeError, match="bug"):
        machine_loop.run_loop(make_ctx(tmp_path, manager=FakeProc()))

    parts.cascade.cascade_quit.assert_called_once()
    assert parts.stop_caddy.call_count == 2


def test_stop_all_stops_worker_then_manager_or_setup_then_tray(parts, tmp_path):
    """FR-21: STOPPING stops the worker, the manager (or setup mode) and the tray in that
    order with the second-quit check, then Caddy, and deletes the token file."""
    worker, setup, tray = FakeProc(1), FakeProc(2), FakeProc(3)
    ctx = make_ctx(tmp_path, worker=worker, setup_proc=setup, tray=tray, token="t")

    machine_loop.stop_all(ctx)

    args, kwargs = parts.cascade.cascade_quit.call_args
    assert args == (worker, setup, tray) and kwargs["second_quit_check"] == ctx.second_quit_check
    parts.stop_caddy.assert_called_once()
    parts.state.write_launcher_state.assert_called_once_with(ld.STOPPING)
    parts.state.delete_token.assert_called_once()
    assert (ctx.worker, ctx.setup_proc, ctx.token) == (None, None, None)


def test_failed_closes_setup_and_waits_for_quit(parts, tmp_path):
    """FAILED stops Caddy and the broadcaster (nothing open or advertised on
    the LAN), deletes the token file, shows the reason in the tray, retries
    nothing, takes only tray requests made from now on, and leaves on Quit."""
    parts.markers.return_value = (None, None, "manager")  # a restart is not a retry
    ctx = make_ctx(tmp_path)
    params = broadcasting(ctx)

    with pytest.raises(QuitRequested):
        machine_loop.failed(ctx, "db down")

    assert not params.exists() and supervision._get_broadcaster_supervisor_for_tests() is None
    assert ctx.markers_since is not None
    parts.stop_caddy.assert_called_once()
    parts.state.delete_token.assert_called_once()
    parts.state.write_launcher_state.assert_called_once_with(ld.FAILED, reason="db down")
    parts.reset.assert_not_called()


def test_a_reset_from_failed_opens_setup(parts, tmp_path):
    """FR-RS-1: the tray's Reset also works from FAILED."""
    parts.markers.return_value = (None, "all", None)
    ctx = make_ctx(tmp_path)

    assert machine_loop.failed(ctx, "db down") == ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH)
    parts.reset.assert_called_once_with(ctx)


@pytest.mark.parametrize("target", ["manager", "all"])
def test_a_restart_from_failed_starts_the_whole_mode(parts, mocker, tmp_path, target):
    """FR-CR-8: FAILED takes a restart of any target as a restart of all, in the mode the settings
    file says (the shared restart-all helper stops what still runs)."""
    mocker.patch.object(machine_loop.settings_file, "setup_status", return_value=("manager_worker", None))
    restart_all = mocker.patch.object(machine_loop.running_children, "restart_all")
    parts.markers.return_value = (None, None, target)
    ctx = make_ctx(tmp_path, mode="worker")  # stale on purpose: the settings file decides

    assert machine_loop.failed(ctx, "The worker kept stopping; restarts are paused") is restart_all.return_value
    restart_all.assert_called_once_with(ctx, "manager_worker")


@pytest.mark.parametrize("stale_mode", [None, "manager_worker"])
def test_a_restart_from_failed_without_a_finished_setup_does_nothing(parts, mocker, tmp_path, stale_mode):
    """FR-CR-8: the mode comes from the settings file only. With setup not finished (also after a Reset
    and a failed setup, when ctx.mode is stale) a restart is ignored; Reset is the way out; the loop
    goes on waiting for Quit."""
    mocker.patch.object(machine_loop.settings_file, "setup_status", return_value=(None, None))
    parts.markers.return_value = (None, None, "all")
    worker = FakeProc(1)

    with pytest.raises(QuitRequested):
        machine_loop.failed(make_ctx(tmp_path, mode=stale_mode, worker=worker), "db down")

    assert not worker.terminated


def test_failed_handles_the_login_click(parts, mocker, tmp_path):
    """FR-AL-6: the Start at login item is also offered in FAILED, and the loop handles its click there."""
    login = mocker.patch.object(machine_loop.login_control, "handle_tray_request")
    ctx = make_ctx(tmp_path)

    with pytest.raises(QuitRequested):
        machine_loop.failed(ctx, "db down")

    login.assert_called_once_with(ctx)


def test_the_loop_binds_the_login_fields_and_lets_go_at_the_end(parts, mocker, tmp_path):
    """FR-AL-6: every state write takes the Start at login fields from the loop context for the loop's
    whole life."""
    mocker.patch.object(machine_loop.settings_file, "setup_status", return_value=("manager", None))
    mocker.patch.object(machine_loop.starting, "start_mode", side_effect=QuitRequested())
    ctx = make_ctx(tmp_path)

    assert machine_loop.run_loop(ctx) == 0

    sources = [c.args[0] for c in parts.state.bind_login_source.call_args_list]
    assert sources[0] is not None and sources[-1] is None


@pytest.mark.parametrize("markers", [(None, "all", None), (None, None, "all")], ids=["reset", "restart"])
def test_failed_resets_and_restarts_nothing_beside_what_cannot_be_ended(parts, mocker, tmp_path, markers):
    """#610: something of an earlier launcher still runs, so FAILED stays and names it."""
    mocker.patch.object(machine_loop.children_record, "current", return_value=mocker.Mock(blocked=True))
    mocker.patch.object(machine_loop.leftovers, "close_earlier", return_value=["worker"])
    restart_all = mocker.patch.object(machine_loop.running_children, "restart_all")
    parts.markers.return_value = markers

    nxt = machine_loop.failed(make_ctx(tmp_path), "db down")

    assert nxt.state == ld.FAILED and "the worker" in nxt.reason
    parts.reset.assert_not_called()
    restart_all.assert_not_called()


UNUSABLE = "sethlans.ini is not owned by the current user"


def _status(mocker, *answers):
    """``setup_status`` answering each of ``answers`` in turn, then the last one for ever."""
    queue = list(answers)
    mocker.patch.object(machine_loop.settings_file, "setup_status",
                        side_effect=lambda: queue.pop(0) if len(queue) > 1 else queue[0])


def test_an_unusable_settings_file_starts_neither_setup_nor_a_mode(parts, mocker):
    """#928: the file is there, so nobody knows that setup is not finished: FAILED says what is wrong."""
    _status(mocker, (None, UNUSABLE))
    assert machine_loop.initial_decision() == ld.Decision(ld.FAILED, reason=UNUSABLE)


@pytest.mark.parametrize("later, expected", [
    pytest.param((None, UNUSABLE), ld.Decision(ld.FAILED, reason=UNUSABLE), id="still-unusable"),
    pytest.param((None, None), ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH), id="moved-away-opens-setup"),
    pytest.param(("worker", None), ld.Decision(ld.STARTING, mode="worker"), id="repaired-starts"),
])
def test_a_restart_looks_at_an_unusable_settings_file_again(parts, mocker, tmp_path, later, expected):
    """#928: Restart in FAILED works once the file is repaired or moved away, as the reason says."""
    _status(mocker, (None, UNUSABLE), later)
    parts.markers.return_value = (None, None, "all")
    assert machine_loop.failed(make_ctx(tmp_path), UNUSABLE) == expected
