# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.running_children` (one pass over the children; FR-CR-2 to FR-CR-7a)."""

from __future__ import annotations

import pytest

from launcher import component_state as cs
from launcher import loop_decisions as ld
from launcher import running_children as rc
from launcher import running_stopping
from launcher import supervision
from tests.unit.launcher._loop_fakes import FakeProc, make_ctx


def _ctx(parts, tmp_path, mode="manager_worker", **fields):
    values = dict(mode=mode, port=8080, manager=FakeProc(pid=1), worker=FakeProc(pid=2), clock=parts.clock)
    values.update(fields)
    ctx = make_ctx(tmp_path, **values)
    ctx.states.reset(mode, manager_up=ctx.manager is not None, worker_up=ctx.worker is not None)
    return ctx


def test_the_manager_is_probed_on_its_waitress_port_not_through_the_front_door(parts):
    """FR-CR-3: the manager's health is the public Waitress app on loopback over plain HTTP; the
    worker's is its page."""
    assert rc.health_url("manager") == "http://127.0.0.1:8090/api/health/"
    assert rc.health_url("worker").startswith("https://127.0.0.1:")


def test_a_worker_that_crashes_waits_for_its_back_off_then_starts_once(parts, tmp_path):
    """FR-CR-2, FR-CR-5: a crash is PENDING for 5 s; a start happens only from a due PENDING and
    only when no process is tracked, never twice."""
    ctx = _ctx(parts, tmp_path)
    ctx.worker.end(1)

    rc.step(ctx)
    assert (ctx.worker, ctx.states.get("worker").state) == (None, cs.PENDING)
    parts.clock.now += 4.9
    rc.step(ctx)
    assert parts.start_worker.call_count == 0
    parts.clock.now += 0.2
    rc.step(ctx)
    first = ctx.worker
    rc.step(ctx)  # STARTING now: nothing is due, nothing starts

    assert parts.start_worker.call_count == 1 and ctx.worker is first
    assert ctx.states.get("worker").state == cs.STARTING  # assigned right after the spawn (FR-CR-7a)


@pytest.mark.parametrize(("ended", "stops_broadcaster"), [("manager", True), ("worker", False)])
def test_a_manager_that_ends_stops_the_broadcaster(parts, tmp_path, ended, stops_broadcaster):
    """FR-CR-4: a manager that ends in RUNNING no longer leaves the
    broadcaster advertising it (its params go too); a worker that ends leaves it alone."""
    ctx = _ctx(parts, tmp_path)
    getattr(ctx, ended).end(1)

    rc.step(ctx)

    assert parts.stop_broadcaster.called is stops_broadcaster


def test_a_due_start_with_a_tracked_process_never_spawns(parts, tmp_path):
    """FR-CR-2: at most one process per component; a PENDING state with a process in the context
    (which should not happen) starts nothing."""
    ctx = _ctx(parts, tmp_path)
    ctx.states.enter("worker", cs.Target(cs.PENDING, due=0.0))

    rc._spawn(ctx, "worker", parts.clock.now)

    parts.start_worker.assert_not_called()


@pytest.mark.parametrize(("target", "name", "starts"), [
    ("all", "worker", False), ("manager", "manager", False), ("manager", "worker", True),
])
def test_the_quit_target_is_read_again_just_before_a_spawn(parts, tmp_path, target, name, starts):
    """FR-CR-2, FR-CR-8: a quit that arrived after the state was set blocks the spawn
    (a full quit blocks both; Quit Manager only the manager)."""
    ctx = _ctx(parts, tmp_path, manager=None, worker=None)
    ctx.states.enter(name, cs.Target(cs.PENDING, due=0.0))
    supervision.request_quit(target)

    rc._spawn(ctx, name, parts.clock.now)

    assert (getattr(ctx, name) is not None) is starts
    assert ctx.states.get(name).state == (cs.STARTING if starts else cs.PENDING)


def test_a_spawn_error_counts_as_an_unexpected_stop(parts, tmp_path):
    """FR-CR-3: a start that raises (a start log an orphan still holds) is an unexpected stop:
    back-off, no process, and the reason does not carry the error's text."""
    parts.start_worker.side_effect = PermissionError("C:/Users/someone/worker-start.log")
    ctx = _ctx(parts, tmp_path, worker=None)
    ctx.states.clear_history("worker")  # _ctx counts the missing worker as a failed first start
    ctx.states.enter("worker", cs.Target(cs.PENDING, due=0.0))

    rc.step(ctx)

    comp = ctx.states.get("worker")
    assert (comp.state, ctx.worker, len(comp.stop_times)) == (cs.PENDING, None, 1)
    assert "someone" not in comp.reason and "restarting in 5 s" in comp.reason


def test_restart_cancels_pending_and_clears_the_stop_list(parts, tmp_path):
    """FR-CR-8: a tray Restart of a waiting or paused component starts it at once and
    forgets its earlier stops."""
    ctx = _ctx(parts, tmp_path, worker=None)
    ctx.states.enter("worker", cs.Target(cs.PAUSED, reason="paused"))
    ctx.states.record_stops("worker", (1.0, 2.0, 3.0, 4.0, 5.0))

    rc.restart(ctx, "worker", parts.clock.now)
    rc.step(ctx)

    assert (ctx.states.get("worker").state, ctx.states.get("worker").stop_times) == (cs.STARTING, [])
    assert parts.start_worker.call_count == 1


def test_restart_of_a_live_process_stops_it_without_waiting_then_starts_a_fresh_one(parts, tmp_path):
    """FR-CR-3, FR-CR-8: terminate now, the fresh start only on a later pass once the old one is gone."""
    ctx = _ctx(parts, tmp_path)
    old = ctx.worker
    old.obeys = False

    rc.restart(ctx, "worker", parts.clock.now)
    assert (old.terminated, ctx.states.get("worker").state) == (True, cs.STOPPING)
    rc.step(ctx)
    assert parts.start_worker.call_count == 0 and ctx.worker is old
    old.end(1)
    rc.step(ctx)
    rc.step(ctx)

    assert parts.start_worker.call_count == 1 and ctx.worker is not old
    assert ctx.states.get("worker").stop_times == []  # a requested stop is not a crash


@pytest.mark.parametrize(("name", "grace"), [("worker", 30.0), ("manager", 15.0)])
def test_stopping_kills_at_kill_at_and_only_once(parts, tmp_path, name, grace):
    """FR-CR-3: a stop that does not end is killed once kill_at passed (30 s worker, 15 s manager)."""
    ctx = _ctx(parts, tmp_path)
    proc = getattr(ctx, name)
    proc.obeys = False
    killed = []
    proc.kill = lambda: killed.append(1)
    rc.restart(ctx, name, parts.clock.now)

    parts.clock.now += grace - 0.1
    rc.step(ctx)
    assert killed == []
    parts.clock.now += 0.2
    rc.step(ctx)
    rc.step(ctx)

    assert killed == [1]


@pytest.mark.parametrize(("answers", "late", "state"), [
    (True, False, cs.ALIVE), (False, False, cs.STARTING), (False, True, cs.STOPPING),
])
def test_a_starting_component_is_probed_once_per_pass(parts, tmp_path, answers, late, state):
    """FR-CR-3: STARTING is probed once; up is ALIVE; past the deadline it is stopped and counts as
    an unexpected stop (PENDING after the process is gone)."""
    ctx = _ctx(parts, tmp_path)
    ctx.states.begin_start("worker", parts.clock.now)
    parts.probe.return_value = answers
    if late:
        parts.clock.now += cs.START_TIMEOUT_SECONDS

    rc.step(ctx)

    assert parts.probe.call_count == 1 and ctx.states.get("worker").state == state
    if late:
        assert ctx.worker.terminated and ctx.states.get("worker").then.state == cs.PENDING


def test_nothing_working_stops_every_tracked_process_then_fails_with_the_last_reason(parts, tmp_path):
    """FR-CR-7: when nothing of the mode works the live process (here a manager whose front door is
    gone) is stopped too, and FAILED comes once none is tracked, with the last reason."""
    ctx = _ctx(parts, tmp_path, worker=None)
    manager = ctx.manager
    ctx.states.enter("front_door", cs.Target(cs.PAUSED, reason="The front door kept stopping"))
    ctx.states.enter("worker", cs.Target(cs.PAUSED, reason="The worker kept stopping; restarts are paused"))

    first = rc.step(ctx)
    second = rc.step(ctx)

    assert first is None and manager.terminated
    assert second == ld.Decision(ld.FAILED, reason="The worker kept stopping; restarts are paused")
    assert ctx.manager is None


def test_a_process_that_survives_kill_is_reported_again_each_minute(parts, tmp_path, caplog):
    """FR-CR-3: a process still there after kill() is never silent: it is logged again about once a
    minute, not on every pass."""
    ctx = _ctx(parts, tmp_path)
    ctx.worker.obeys = False
    rc.restart(ctx, "worker", parts.clock.now)
    parts.clock.now += 31.0
    rc.step(ctx)  # the kill

    with caplog.at_level("ERROR", logger=running_stopping.logger.name):
        for _ in range(3):
            parts.clock.now += 30.0
            rc.step(ctx)

    assert len([r for r in caplog.records if "still running after kill" in r.message]) == 1


def test_stopping_everything_also_retargets_a_component_that_is_already_stopping(parts, tmp_path):
    """FR-CR-7: when the machine stops, a worker that is stopping for a restart ends STOPPED, so nothing
    starts again while the rest is stopped."""
    ctx = _ctx(parts, tmp_path)
    ctx.worker.obeys = False
    rc.restart(ctx, "worker", parts.clock.now)

    rc._stop_all_tracked(ctx, parts.clock.now)

    assert ctx.states.get("worker").then.state == cs.STOPPED and ctx.states.get("manager").state == cs.STOPPING


def test_restart_all_stops_the_worker_then_the_manager_and_starts_again(parts, mocker, tmp_path):
    """FR-LN-1, FR-CR-8: the one restart-all helper (tray Restart all, Restart in FAILED)."""
    cascade_quit = mocker.patch.object(rc.cascade, "cascade_quit")
    ctx = _ctx(parts, tmp_path)
    worker, manager = ctx.worker, ctx.manager

    assert rc.restart_all(ctx, "manager_worker") == ld.Decision(ld.STARTING, mode="manager_worker")

    assert cascade_quit.call_args.args[:3] == (worker, manager, None)
    assert (ctx.worker, ctx.manager) == (None, None)


@pytest.mark.parametrize("var", ["SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT", "SETHLANS_WORKER_UI_PORT"])
def test_a_bad_worker_port_fails_the_worker_only_when_probed(parts, tmp_path, monkeypatch, var):
    """#550: a STARTING worker whose port setting is not a port number used to raise out of the
    probe (and the loop stopped the healthy manager); now it is the worker's failure, with the
    setting named in its reason, and the manager stays ALIVE."""
    monkeypatch.setenv(var, "abc")
    ctx = _ctx(parts, tmp_path)
    ctx.states.mark_alive("manager", parts.clock.now)
    ctx.states.begin_start("worker", parts.clock.now)

    decision = rc.step(ctx)

    worker = ctx.states.get("worker")
    assert decision is None and ctx.worker.terminated
    assert worker.state == cs.STOPPING and worker.then.state == cs.PENDING
    assert var in worker.then.reason and "'abc'" in worker.then.reason
    assert ctx.states.get("manager").state == cs.ALIVE and not ctx.manager.terminated


def test_a_bad_worker_port_is_a_failed_start_not_a_spawn(parts, tmp_path, monkeypatch):
    """#550: with a bad worker port a due start spawns nothing and the worker waits in its back-off
    with the setting named; the manager is untouched."""
    monkeypatch.setenv("SETHLANS_WORKER_UI_PORT", "99999")
    ctx = _ctx(parts, tmp_path, worker=None)
    ctx.states.clear_history("worker")  # _ctx counts the missing worker as a failed first start
    ctx.states.mark_alive("manager", parts.clock.now)
    ctx.states.enter("worker", cs.Target(cs.PENDING, due=0.0))

    decision = rc.step(ctx)

    worker = ctx.states.get("worker")
    parts.start_worker.assert_not_called()
    assert decision is None and ctx.worker is None
    assert worker.state == cs.PENDING and len(worker.stop_times) == 1
    assert "SETHLANS_WORKER_UI_PORT" in worker.reason and "99999" in worker.reason
    assert ctx.states.get("manager").state == cs.ALIVE


def _pauses(caplog):
    return [(r.levelname, r.getMessage()) for r in caplog.records if "restarts are paused" in r.getMessage()]


PAUSE_WARNING = ("WARNING", "The worker kept stopping; restarts are paused")


def test_the_fifth_unexpected_stop_logs_the_pause_once(parts, tmp_path, caplog):
    """#684: the four stops before the pause do not say it; the fifth does, in one warning."""
    ctx = _ctx(parts, tmp_path)
    for stop in range(1, 6):
        ctx.worker.end(1)
        rc.step(ctx)
        assert _pauses(caplog) == ([PAUSE_WARNING] if stop == 5 else [])
        parts.clock.now += 60.0
        rc.step(ctx)  # the next start, or nothing once paused

    assert _pauses(caplog) == [PAUSE_WARNING]
