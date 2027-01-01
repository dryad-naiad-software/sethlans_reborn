# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.restart_policy` (FR-CR-4, FR-CR-5, FR-CR-9)."""

from __future__ import annotations

import pytest

from launcher import restart_policy as rp
from launcher.component_state import START_TIMEOUT_SECONDS


@pytest.mark.parametrize(("component", "code", "kind"), [
    pytest.param(rp.WORKER, 0, rp.STOPPED, id="worker-0-asked-to-stop"),
    pytest.param(rp.WORKER, 4, rp.NOT_RESTARTABLE, id="worker-4-enrollment-failed"),
    pytest.param(rp.WORKER, 5, rp.NOT_RESTARTABLE, id="worker-5-page-password"),
    pytest.param(rp.WORKER, 13, rp.NOT_RESTARTABLE, id="worker-13-data-folder"),  # #928
    pytest.param(rp.MANAGER, 11, rp.NOT_RESTARTABLE, id="manager-11-first-start"),
    pytest.param(rp.MANAGER, 13, rp.NOT_RESTARTABLE, id="manager-13-data-folder"),
    pytest.param(rp.MANAGER, 12, rp.NO_ADMIN, id="manager-12-no-admin"),
    pytest.param(rp.MANAGER, 14, rp.SHUT_DOWN, id="manager-14-shut-down-in-the-web-app"),  # #887
    pytest.param(rp.WORKER, 1, rp.RESTART, id="worker-1-unexpected"),
    pytest.param(rp.WORKER, None, rp.RESTART, id="worker-no-code-unexpected"),
    pytest.param(rp.MANAGER, 0, rp.RESTART, id="manager-0-unexpected"),
    pytest.param(rp.WORKER, 11, rp.RESTART, id="a-manager-code-means-nothing-for-the-worker"),
])
def test_stop_classes_by_exit_code(component, code, kind):
    """FR-CR-4: the exit code picks the class; only the listed codes are not restarted."""
    assert rp.decide(component, code, (), 100.0, None).kind == kind


def test_the_exit_codes_match_the_workers_own():
    """FR-CR-4: the launcher imports no worker code, so a test keeps its copies of the worker's
    exit codes (4 enrollment failed, 5 page password) equal to the worker's."""
    from sethlans_worker_agent import enrollment_start, ui_password_env
    assert (rp.WORKER_ENROLL_FAILED, rp.WORKER_PASSWORD_FAILED) == (
        enrollment_start.ENROLL_FAILED, ui_password_env.UI_PASSWORD_FAILED)


def test_back_off_steps_then_the_fifth_stop_pauses():
    """FR-CR-5: 5, 10, 20, 40 s for the first four unexpected stops in 10 minutes; the fifth pauses."""
    times: tuple = ()
    delays = []
    for now in (0.0, 6.0, 17.0, 38.0):
        decision = rp.decide(rp.WORKER, 1, times, now, None)
        delays.append((decision.kind, decision.delay))
        times = decision.stop_times
    fifth = rp.decide(rp.WORKER, 1, times, 100.0, None)

    assert delays == [(rp.RESTART, 5.0), (rp.RESTART, 10.0), (rp.RESTART, 20.0), (rp.RESTART, 40.0)]
    assert (fifth.kind, len(fifth.stop_times)) == (rp.PAUSE, 5)
    assert rp.paused_reason(rp.WORKER) == "The worker kept stopping; restarts are paused"


def test_stops_older_than_ten_minutes_leave_the_window():
    """FR-CR-5: for a component that came up since, stops older than 10 minutes no longer count, so the
    back-off starts again and one that runs and stops now and then never pauses."""
    old = (0.0, 1.0, 2.0, 3.0)

    inside = rp.decide(rp.WORKER, 1, old, 599.0, 10.0)
    outside = rp.decide(rp.WORKER, 1, old, 700.0, 10.0)

    assert inside.kind == rp.PAUSE
    assert (outside.kind, outside.delay, outside.stop_times) == (rp.RESTART, 5.0, (700.0,))


@pytest.mark.parametrize("component", [rp.MANAGER, rp.WORKER])
def test_the_fifth_start_in_a_row_that_never_answers_pauses(component):
    """#696: each start is stopped after the real 180 s and the next one waits for the back-off, so the five
    stops span more than ten minutes; they count all the same, and the fifth pauses."""
    times, now, kinds = (), 0.0, []
    for _ in range(5):
        now += START_TIMEOUT_SECONDS
        decision = rp.decide(component, None, times, now, None)
        kinds.append(decision.kind)
        times, now = decision.stop_times, now + decision.delay

    assert kinds == [rp.RESTART] * 4 + [rp.PAUSE]
    assert times[-1] - times[0] > rp.WINDOW_SECONDS


@pytest.mark.parametrize(("up_at", "kept"), [
    pytest.param(None, (0.0, 100.0), id="never-came-up"),
    pytest.param(50.0, (100.0,), id="came-up-between-the-two"),
    pytest.param(100.0, (100.0,), id="at-the-moment-of-a-stop-is-not-since"),
    pytest.param(150.0, (), id="came-up-after-both"),
])
def test_an_old_stop_is_dropped_only_when_the_component_came_up_since_it(up_at, kept):
    """#696, FR-CR-5: of two stops older than ten minutes, only those before the last coming up go."""
    assert rp.decide(rp.WORKER, 1, (0.0, 100.0), 900.0, up_at).stop_times == kept + (900.0,)


def test_requested_classes_leave_the_window_alone():
    """FR-CR-5: a stop that is not unexpected adds no time to the window."""
    assert rp.decide(rp.WORKER, 0, (1.0, 2.0), 50.0, None).stop_times == (1.0, 2.0)
