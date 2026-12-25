# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.component_state` (FR-CR-2, FR-CR-7, FR-CR-8)."""

from __future__ import annotations

import pytest

from launcher import component_state as cs
from launcher import restart_policy as rp


def _states(mode="manager_worker", **kwargs) -> cs.Components:
    states = cs.Components()
    states.reset(mode, **{"manager_up": True, "worker_up": True, **kwargs})
    return states


@pytest.mark.parametrize(("mode", "names"), [
    ("manager", ["manager", "front_door"]),
    ("worker", ["worker"]),
    ("manager_worker", ["manager", "front_door", "worker"]),
])
def test_reset_makes_the_components_of_the_mode(mode, names):
    """FR-CR-1, FR-CR-2: the mode's components start ALIVE; reset forgets everything before
    (nothing pending, no stop list, no setup reason), as enter_running does."""
    states = _states("manager_worker")
    states.enter("worker", cs.Target(cs.PENDING, due=9.0, reason="x; restarting in 5 s"))
    states.record_stops("worker", (1.0, 2.0))
    states.setup_reason = "no admin"

    states.reset(mode, manager_up=True, worker_up=True)

    assert {n: states.get(n).state for n in ("manager", "front_door", "worker") if states.get(n)} == dict.fromkeys(
        names, cs.ALIVE)
    assert states.setup_reason is None and states.take_note() is None


@pytest.mark.parametrize(("code", "state", "delay"), [
    (None, cs.PENDING, 5.0), (4, cs.NOT_RESTARTABLE, None),
])
def test_a_worker_whose_first_start_failed_is_classified_like_any_other_stop(code, state, delay):
    """FR-CR-4, FR-CR-5: a worker that did not start is retried after the back-off (unattended nodes
    retry), unless its exit code says a restart cannot help; its reason is what the tray already shows
    plus the wait."""
    states = _states(worker_up=False, note="The worker could not start", worker_exit=code, now=100.0)
    worker = states.get("worker")

    assert worker.state == state
    if delay:
        assert (worker.due, worker.reason, len(worker.stop_times)) == (
            100.0 + delay, "The worker could not start; restarting in 5 s", 1)
    assert states.machine_working() is True  # the manager side works either way


@pytest.mark.parametrize(("worker", "remains"), [
    (cs.Target(cs.ALIVE), True), (cs.Target(cs.PENDING, due=5.0, reason="r"), True),
    (cs.Target(cs.PAUSED, reason="p"), False), (cs.Target(cs.STOPPED), False),
    (cs.Target(cs.NOT_RESTARTABLE, reason="n"), False),
])
def test_worker_remains_for_quit_manager(worker, remains):
    """FR-CR-8: Quit Manager quits only the manager while the worker is ALIVE, STARTING or PENDING."""
    states = _states()
    states.enter("worker", worker)
    assert states.worker_remains() is remains


@pytest.mark.parametrize(("then", "remains"), [(cs.Target(cs.PENDING, due=1.0), True), (cs.Target(cs.STOPPED), False)])
def test_a_stopping_worker_remains_only_on_its_way_to_a_fresh_start(then, remains):
    """FR-CR-8: STOPPING counts only when it ends in a fresh start (a tray Restart)."""
    states = _states()
    states.begin_stop("worker", 0.0, then)
    assert states.worker_remains() is remains


def test_the_manager_and_its_front_door_count_as_one():
    """FR-CR-7: the manager side works only while both work; a worker keeps the machine going."""
    states = _states()
    states.enter("manager", cs.Target(cs.PAUSED, reason="p"))
    assert (states.manager_side_working(), states.machine_working()) == (False, True)
    states.enter("worker", cs.Target(cs.STOPPED))
    assert states.machine_working() is False


def test_the_reason_is_written_once_per_change():
    """FR-CR-5: a new reason is given once (the tray notifies on a change); the same one is not
    given again; a component that works again clears it."""
    states = _states()
    states.enter("worker", cs.Target(cs.PENDING, due=5.0, reason="stopped; restarting in 5 s"))

    first, second = states.take_note(), states.take_note()
    states.begin_start("worker", 5.0)
    states.mark_alive("worker", 6.0)

    assert (first, second) == (("stopped; restarting in 5 s",), None)
    assert states.take_note() == (None,)
    assert states.last_reason == "stopped; restarting in 5 s"


def test_stop_ends_in_its_target_and_a_restart_can_change_it():
    """FR-CR-2, FR-CR-8: STOPPING takes `then` when the process is gone; a tray Restart during the
    stop changes it."""
    states = _states()
    states.begin_stop("worker", 10.0, cs.Target(cs.STOPPED))
    assert states.get("worker").kill_at == 10.0 + cs.KILL_GRACE_SECONDS[rp.WORKER]
    states.retarget("worker", cs.Target(cs.PENDING, due=11.0))
    states.finish_stop("worker")
    assert (states.get("worker").state, states.start_due("worker", 10.9), states.start_due("worker", 11.0)) == (
        cs.PENDING, False, True)


@pytest.mark.parametrize(("kind", "state"), [
    (rp.RESTART, cs.PENDING), (rp.PAUSE, cs.PAUSED), (rp.NOT_RESTARTABLE, cs.NOT_RESTARTABLE), (rp.STOPPED, cs.STOPPED),
])
def test_target_for_maps_a_decision_to_a_state(kind, state):
    """FR-CR-4, FR-CR-5: a policy decision names the next state; a restart's reason says when."""
    target = cs.target_for(rp.Decision(kind, delay=20.0), 100.0, "The worker stopped", rp.WORKER)
    assert target.state == state
    if kind == rp.RESTART:
        assert (target.due, target.reason) == (120.0, "The worker stopped; restarting in 20 s")


def test_a_pause_after_a_requested_stop_is_logged_when_the_state_is_taken(caplog):
    """#684: a pause that waits behind STOPPING is not logged at the stop request, once when PAUSED is taken."""
    states = _states()
    reason = rp.paused_reason(rp.WORKER)
    states.begin_stop("worker", 0.0, cs.Target(cs.PAUSED, reason=reason))
    assert reason not in caplog.messages

    states.finish_stop("worker")

    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [("WARNING", reason)]
