# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.running` (the ``RUNNING`` state; FR-LN-1, FR-RS-1)."""

from __future__ import annotations

import threading

import pytest

from launcher import loop_decisions as ld
from launcher import running, supervision
from launcher.health_probe import QuitRequested
from tests.unit.launcher._loop_fakes import FakeProc, make_ctx


@pytest.fixture
def parts(mocker):
    m = mocker.MagicMock()
    m.markers = mocker.patch("launcher.loop_context.LoopContext.consume_markers", return_value=(None, None, None, None))
    m.restart_all = mocker.patch.object(running.running_children, "restart_all")
    m.reset = mocker.patch.object(running.reset_setup, "reset_running")
    m.step = mocker.patch.object(running.running_children, "step", return_value=None)
    m.restart = mocker.patch.object(running.running_children, "restart")
    # One poll, then a quit, so run() ends when nothing else does.
    mocker.patch.object(running.supervision, "wait_or_quit",
                        side_effect=lambda timeout: supervision.request_quit())
    return m


def _ctx(tmp_path, **fields):
    ctx = make_ctx(tmp_path, mode="manager_worker", port=8080, manager=FakeProc(pid=1), worker=FakeProc(pid=2),
                   **fields)
    ctx.states.reset("manager_worker", manager_up=ctx.manager is not None, worker_up=ctx.worker is not None)
    return ctx


def test_quit_stops_everything(parts, tmp_path):
    """FR-21, issue #163: a tray Quit leaves RUNNING through the loop's quit path."""
    supervision.request_quit()
    with pytest.raises(QuitRequested):
        running.run(_ctx(tmp_path))


def test_reset_resets_and_opens_setup_fresh(parts, tmp_path):
    """FR-RS-1: a tray Reset runs the reset and goes to SETUP with a fresh token."""
    parts.markers.return_value = (None, "all", "manager", None)
    ctx = _ctx(tmp_path)

    assert running.run(ctx) == ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH)
    parts.reset.assert_called_once_with(ctx)
    parts.restart.assert_not_called()


def test_restart_manager_goes_to_the_children_without_waiting(parts, tmp_path):
    """Issue #345 (tray Restart reaches the loop), FR-CR-3, FR-CR-8: a restart is begun on the
    manager's component with the loop's clock; the pass goes on."""
    parts.markers.side_effect = [(None, None, "manager", None), (None, None, None, None)]
    ctx = _ctx(tmp_path)

    with pytest.raises(QuitRequested):
        running.run(ctx)

    (got_ctx, name, now), = [call.args for call in parts.restart.call_args_list]
    assert (got_ctx, name, isinstance(now, float)) == (ctx, "manager", True)
    assert parts.step.call_count == 1  # the same pass goes on to the children


def test_restart_manager_also_restarts_the_front_door(parts, tmp_path, mocker):
    """FR-CR-8: Restart manager restarts the manager and gives the front door its restart too."""
    front = mocker.patch.object(running.front_door, "restart")
    parts.markers.side_effect = [(None, None, "manager", None), (None, None, None, None)]
    ctx = _ctx(tmp_path)

    with pytest.raises(QuitRequested):
        running.run(ctx)

    front.assert_called_once()
    assert front.call_args.args[0] is ctx


@pytest.mark.parametrize(("mode", "restarted"), [("manager_worker", True), ("manager", False)])
def test_restart_worker_restarts_only_the_worker(parts, tmp_path, mocker, mode, restarted):
    """FR-CR-8: a Restart worker marker restarts the worker alone (not the manager or the front door); a
    mode with no worker restarts nothing."""
    front = mocker.patch.object(running.front_door, "restart")
    parts.markers.side_effect = [(None, None, None, "worker"), (None, None, None, None)]
    ctx = _ctx(tmp_path)
    ctx.mode = mode

    with pytest.raises(QuitRequested):
        running.run(ctx)

    assert [call.args[1] for call in parts.restart.call_args_list] == (["worker"] if restarted else [])
    front.assert_not_called()


def test_both_restart_markers_in_one_pass_are_the_two_single_restarts(parts, tmp_path, mocker):
    """FR-CR-8: Restart manager and Restart worker together restart the manager (with its front door)
    and then the worker; the Restart-all cascade is never used in RUNNING."""
    front = mocker.patch.object(running.front_door, "restart")
    parts.markers.side_effect = [(None, None, "manager", "worker"), (None, None, None, None)]

    with pytest.raises(QuitRequested):
        running.run(_ctx(tmp_path))

    assert [call.args[1] for call in parts.restart.call_args_list] == ["manager", "worker"]
    front.assert_called_once()
    parts.restart_all.assert_not_called()


def test_a_quit_beats_every_other_request_of_its_pass(parts, tmp_path):
    """FR-CR-8, FR-RS-1: a Quit in the same pass as Reset and both restarts: only the quit is carried out."""
    parts.markers.side_effect = [("all", "all", "manager", "worker")]
    with pytest.raises(QuitRequested):
        running.run(_ctx(tmp_path))
    assert supervision.quit_requested()  # so a second click during the stop kills at once
    parts.restart.assert_not_called()
    parts.reset.assert_not_called()


def test_restart_in_worker_mode_has_no_manager_to_restart(parts, tmp_path):
    """FR-LN-1: a manager restart in worker mode restarts nothing."""
    parts.markers.side_effect = [(None, None, "manager", None), (None, None, None, None)]
    ctx = _ctx(tmp_path)
    ctx.mode = "worker"

    with pytest.raises(QuitRequested):
        running.run(ctx)

    parts.restart.assert_not_called()


def test_restart_all_stops_both_and_starts_again(parts, tmp_path):
    """FR-LN-1: Restart with target all hands over to the shared restart-all helper."""
    parts.markers.return_value = (None, None, "all", None)
    ctx = _ctx(tmp_path)

    assert running.run(ctx) == parts.restart_all.return_value
    parts.restart_all.assert_called_once_with(ctx, "manager_worker")


def test_a_decision_from_the_children_ends_running(parts, tmp_path):
    """FR-CR-4, FR-CR-7: what the children's pass decides (SETUP, FAILED) is where the loop goes."""
    parts.step.return_value = ld.Decision(ld.FAILED, reason="The worker kept stopping; restarts are paused")

    assert running.run(_ctx(tmp_path)) == parts.step.return_value


def test_a_signal_stops_the_running_loop(mocker, tmp_path):
    """Concurrency review #1: SIGTERM/SIGINT (the handler only sets a flag) ends RUNNING
    within a poll, through the loop's quit path."""
    mocker.patch("launcher.loop_context.LoopContext.consume_markers", return_value=(None, None, None, None))
    mocker.patch.object(running.running_children, "setup_state")
    ctx = _ctx(tmp_path)
    outcome = []

    def run():
        try:
            running.run(ctx)
        except QuitRequested:
            outcome.append("quit")
    thread = threading.Thread(target=run, daemon=True)
    thread.start()

    supervision._graceful_shutdown(15, None)
    thread.join(timeout=10)

    assert outcome == ["quit"]


def test_the_login_click_is_handled_each_pass_before_the_requests(parts, tmp_path, mocker):
    """FR-AL-6: the loop reads the Start at login click itself, after the quit check and before the
    restart handling, on every pass."""
    order = []
    mocker.patch.object(running.login_control, "handle_tray_request", side_effect=lambda ctx: order.append("login"))
    parts.markers.side_effect = lambda: order.append("markers") or (None, None, None, None)
    ctx = _ctx(tmp_path)

    with pytest.raises(QuitRequested):
        running.run(ctx)

    assert order == ["login", "markers"]


def test_each_pass_takes_ended_children_off_the_record(parts, mocker, tmp_path):
    """#610: a child seen to end leaves the launcher's record while Sethlans runs."""
    prune = mocker.patch.object(running.children_record, "prune")

    with pytest.raises(QuitRequested):
        running.run(_ctx(tmp_path))

    prune.assert_called()
