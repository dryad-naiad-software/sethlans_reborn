# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.restart_policy` (FR-CR-4, FR-CR-5, FR-CR-9)."""

from __future__ import annotations

import pytest

from launcher import restart_policy as rp


@pytest.mark.parametrize(("component", "code", "kind"), [
    pytest.param(rp.WORKER, 0, rp.STOPPED, id="worker-0-asked-to-stop"),
    pytest.param(rp.WORKER, 4, rp.NOT_RESTARTABLE, id="worker-4-enrollment-failed"),
    pytest.param(rp.WORKER, 5, rp.NOT_RESTARTABLE, id="worker-5-page-password"),
    pytest.param(rp.MANAGER, 11, rp.NOT_RESTARTABLE, id="manager-11-first-start"),
    pytest.param(rp.MANAGER, 13, rp.NOT_RESTARTABLE, id="manager-13-data-folder"),
    pytest.param(rp.MANAGER, 12, rp.NO_ADMIN, id="manager-12-no-admin"),
    pytest.param(rp.WORKER, 1, rp.RESTART, id="worker-1-unexpected"),
    pytest.param(rp.WORKER, None, rp.RESTART, id="worker-no-code-unexpected"),
    pytest.param(rp.MANAGER, 0, rp.RESTART, id="manager-0-unexpected"),
    pytest.param(rp.WORKER, 11, rp.RESTART, id="a-manager-code-means-nothing-for-the-worker"),
])
def test_stop_classes_by_exit_code(component, code, kind):
    """FR-CR-4: the exit code picks the class; only the listed codes are not restarted."""
    assert rp.decide(component, code, (), 100.0).kind == kind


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
        decision = rp.decide(rp.WORKER, 1, times, now)
        delays.append((decision.kind, decision.delay))
        times = decision.stop_times
    fifth = rp.decide(rp.WORKER, 1, times, 100.0)

    assert delays == [(rp.RESTART, 5.0), (rp.RESTART, 10.0), (rp.RESTART, 20.0), (rp.RESTART, 40.0)]
    assert (fifth.kind, len(fifth.stop_times)) == (rp.PAUSE, 5)
    assert rp.paused_reason(rp.WORKER) == "The worker kept stopping; restarts are paused"


def test_stops_older_than_ten_minutes_leave_the_window():
    """FR-CR-5: the window is the last 10 minutes; older stops no longer count, so the back-off
    starts again and a slow crash loop never pauses."""
    old = (0.0, 1.0, 2.0, 3.0)

    inside = rp.decide(rp.WORKER, 1, old, 599.0)
    outside = rp.decide(rp.WORKER, 1, old, 700.0)

    assert inside.kind == rp.PAUSE
    assert (outside.kind, outside.delay, outside.stop_times) == (rp.RESTART, 5.0, (700.0,))


def test_requested_classes_leave_the_window_alone():
    """FR-CR-5: a stop that is not unexpected adds no time to the window."""
    assert rp.decide(rp.WORKER, 0, (1.0, 2.0), 50.0).stop_times == (1.0, 2.0)
