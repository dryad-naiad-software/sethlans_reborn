# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The upload gate's lookup time budget (issue #270) and the credentials that need no lookup (issue #592)."""

import pytest

from sethlans_manager import upload_auth
from sethlans_manager.upload_accepted import ACCEPTED_SECONDS, AcceptedCredentials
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


@pytest.fixture
def ask(mocker, monkeypatch):
    """The check of a worker token on an upload path; every lookup finds a worker, on a fake clock."""
    clock = _Clock()
    monkeypatch.setattr(upload_auth, 'budget', LookupBudget(clock=clock))
    monkeypatch.setattr(upload_auth, 'accepted', AcceptedCredentials(clock=clock))
    mocker.patch('django.db.close_old_connections')
    rows = mocker.patch('rest_framework.authtoken.models.Token.objects.filter')
    rows.return_value.exists.return_value = True

    def _ask(token):
        """``(error, was it looked up?)``"""
        rows.reset_mock()
        error, lookup = upload_auth.judge_headers('/api/jobs/1/upload_output/', {'AUTHORIZATION': f'Token {token}'})
        if lookup is not None:
            error = upload_auth.run_lookup(lookup)
        return error, rows.called

    _ask.clock, _ask.rows = clock, rows
    return _ask


def _spend(monkeypatch):
    monkeypatch.setattr(upload_auth, 'budget', LookupBudget(seconds=0))


def test_over_budget_answers_503_without_a_query(ask, monkeypatch):
    """#270: over budget is 503 with ``Retry-After``; the database is not asked."""
    _spend(monkeypatch)
    error, looked_up = ask('abc')
    assert (error.code, looked_up) == (503, False)
    assert ('Retry-After', '1') in error.extra_headers


def test_an_accepted_credential_passes_while_the_budget_is_spent(ask, monkeypatch):
    """#592: a flood of made-up credentials does not stop one accepted within the last minute."""
    assert ask('abc') == (None, True)
    _spend(monkeypatch)
    ask.clock.now += ACCEPTED_SECONDS - 1
    assert ask('abc') == (None, False)
    assert ask('other')[0].code == 503
    ask.clock.now += 1
    assert ask('abc')[0].code == 503


def test_a_refused_credential_is_looked_up_each_time(ask):
    """#592: only accepted credentials are remembered."""
    ask.rows.return_value.exists.return_value = False
    for _ in range(2):
        error, looked_up = ask('abc')
        assert (error.code, looked_up) == (401, True)


def test_accepted_credentials_are_bounded_and_hashed():
    """#592: the oldest goes when the table is full; no key holds the credential,
    and the same text as another kind of credential is another key."""
    accepted = AcceptedCredentials(size=2, clock=_Clock())
    keys = [accepted.key('worker', token) for token in ('secret-a', 'secret-b', 'secret-c')]
    for key in keys:
        accepted.add(key, 100.0)
    assert [accepted.has(key) for key in keys] == [False, True, True]
    assert not any(b'secret' in key for key in keys)
    assert not accepted.has(accepted.key('session', 'secret-c'))
