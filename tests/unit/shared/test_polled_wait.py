# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`shared.polled_wait` (issue #690)."""

import pytest

from shared import polled_wait


@pytest.fixture
def clock(mocker):
    """``polled_wait``'s clock: only a wait moves it."""
    now = [100.0]
    mocker.patch.object(polled_wait, "time", spec=["monotonic"]).monotonic.side_effect = lambda: now[0]
    return now


def test_a_limit_that_gets_shorter_ends_a_wait_already_running(clock):
    """#690: the limit is read again at every poll, and has really passed when the wait gives up."""
    def attempt(step):
        clock[0] += step
        return False

    limit = {"not_after": 10_000.0}

    def not_after(deadline):
        if clock[0] >= 110.0:  # the session ends 10 s into a 30 s wait
            limit["not_after"] = 114.3
        return min(deadline, limit["not_after"])

    assert polled_wait.wait_polled(attempt, 30.0, not_after) is False
    assert clock[0] == pytest.approx(114.3)


@pytest.mark.parametrize("done", [True, False])
def test_with_no_time_left_it_still_looks_once(clock, done):
    """#690: a process that has already ended is seen also after the deadline."""
    steps = []

    assert polled_wait.wait_polled(lambda step: steps.append(step) or done, 5.0, lambda _deadline: 0.0) is done
    assert steps == [0.0]


def test_without_a_changing_limit_it_is_one_plain_wait():
    """#690: the worker's Caddy is waited for as before."""
    steps = []

    assert polled_wait.wait_polled(lambda step: steps.append(step) or False, 5.0) is False
    assert steps == [5.0]
