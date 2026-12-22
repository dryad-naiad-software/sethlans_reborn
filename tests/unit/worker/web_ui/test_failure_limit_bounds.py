# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker page failure limit's keys, table cap and sweep cost (issue #336)."""
from sethlans_worker_agent.web_ui import auth
from sethlans_worker_agent.web_ui.auth_guard import MAX_KEYS, FailureLimit
from tests.unit.worker._page_password import fast_hash, write_hash


def _check(password, client):
    return auth.check_bearer({'HTTP_AUTHORIZATION': f'Bearer {password}', 'REMOTE_ADDR': client})


def test_rotating_addresses_in_one_64_share_the_failure_budget(worker_home):
    """Issue #336: ten failures from ten addresses of one /64 lock that /64 out, not the next one."""
    write_hash(worker_home, fast_hash('test-token'))
    auth.reset_for_tests()
    try:
        assert [_check('', f'2001:db8:1:2::{n:x}') for n in range(1, 11)] == [auth.BAD] * 10
        assert _check('test-token', '2001:db8:1:2::beef') == auth.LIMITED
        assert _check('test-token', '2001:db8:1:3::1') == auth.OK
    finally:
        auth.reset_for_tests()


def test_a_check_does_not_scan_the_whole_table(monkeypatch):
    """Issue #336: with far more than 1024 live keys, one attempt looks at one key only."""
    limit = FailureLimit(clock=lambda: 0.0)
    for n in range(1100):
        limit.begin(f'client-{n}')
    looked_at = []
    real = limit._prune
    monkeypatch.setattr(limit, '_prune', lambda client, now: looked_at.append(client) or real(client, now))
    limit.begin('one-more')
    assert looked_at == ['one-more']


def test_the_table_never_passes_its_cap_and_evicts_the_longest_idle():
    """Issue #336: at the cap a new key pushes out the one whose last counted attempt is oldest."""
    limit = FailureLimit(limit=2, clock=lambda: 0.0, max_keys=3)
    for client in ('a', 'b', 'c', 'a', 'd'):
        limit.begin(client)
    assert list(limit._attempts) == ['c', 'a', 'd']
    assert limit.begin('a') is None
    assert MAX_KEYS >= 1024


def test_expired_keys_are_dropped_by_a_later_attempt():
    """Issue #336: entries past the window leave the table without ever being asked for again."""
    now = [0.0]
    limit = FailureLimit(clock=lambda: now[0])
    limit.begin('old-1')
    limit.begin('old-2')
    now[0] = 30.0
    limit.begin('recent')
    now[0] = 60.0
    limit.begin('new')
    assert list(limit._attempts) == ['recent', 'new']
