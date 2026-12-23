# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The upload gate's lookup time budget on Waitress's network thread (issue #270)."""

import pytest

from sethlans_manager import upload_auth
from sethlans_manager.upload_refusals import LookupBudget, OverBudget


class _Clock:
    now = 100.0

    def __call__(self):
        return self.now


def _lookup(budget, clock, seconds):
    with budget.charge():
        clock.now += seconds


def test_no_lookup_once_the_window_is_used_up():
    """#270: 50 ms per second, then refused until a window after the overrun."""
    clock = _Clock()
    budget = LookupBudget(clock=clock)
    for _ in range(5):
        _lookup(budget, clock, 0.011)
    with pytest.raises(OverBudget):
        _lookup(budget, clock, 0)
    clock.now += 0.99
    with pytest.raises(OverBudget):
        _lookup(budget, clock, 0)
    clock.now += 0.02
    _lookup(budget, clock, 0.001)


def test_a_very_slow_lookup_is_followed_by_a_full_window():
    """#270: a lookup longer than the window does not allow the next one at once."""
    clock = _Clock()
    budget = LookupBudget(clock=clock)
    _lookup(budget, clock, 10.0)
    with pytest.raises(OverBudget):
        _lookup(budget, clock, 0)


def test_over_budget_answers_503_without_a_query(monkeypatch):
    """#270: over budget is 503 with ``Retry-After``; no database is touched (this test has none)."""
    monkeypatch.setattr(upload_auth, 'budget', LookupBudget(seconds=0))
    error = upload_auth.refusal('/api/jobs/1/upload_output/', {'AUTHORIZATION': 'Token abc'})
    assert error.code == 503
    assert ('Retry-After', '1') in error.extra_headers
