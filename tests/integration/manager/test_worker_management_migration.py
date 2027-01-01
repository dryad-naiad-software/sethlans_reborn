# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Migrations ``0041``-``0043`` (worker management WM-ST-1, WM-NM-1, WM-NM-3, WM-NM-4).

Existing workers are enrolled before approval existed: they stay ``accepted``,
each gets its own uuid, a unique name made from its hostname (with the
suffix rule) and ``first_seen`` copied from ``last_seen``; new rows are
``pending``; the hostname stops being unique; and the whole round trip
works backwards. One trip serves all checks, each as a subtest.
"""

import pytest
from django.db import IntegrityError, connection, transaction

from .migration_helpers import migrate_to, migrate_to_latest

BEFORE = [('workers', '0040_client_kind_unreal')]
AFTER = [('workers', '0043_worker_management_constraints')]
LONG_PREFIX = 'x' * 63


@pytest.fixture
def at_0040(transactional_db):
    try:
        yield migrate_to(BEFORE)
    finally:
        migrate_to_latest()


def _seed(apps, hostnames):
    workers = apps.get_model('workers', 'Worker').objects
    return [workers.create(hostname=hostname).pk for hostname in hostnames]


def _rows(apps, pks):
    return list(apps.get_model('workers', 'Worker').objects.filter(pk__in=pks).order_by('pk'))


def _check_own_uuid_and_unique_name(rows):
    """WM-NM-1, WM-NM-4: no shared uuid; the cut can make two names equal, so the second is suffixed."""
    assert len({row.uuid for row in rows}) == len(rows)
    assert [row.name for row in rows] == [
        'apple', 'banana', LONG_PREFIX, LONG_PREFIX[:59] + ' (2)', 'a_b', 'worker']
    assert all(row.name_key == row.name.casefold() for row in rows)


def _check_old_row_accepted_and_first_seen_is_last_seen(row, last_seen):
    """WM-ST-1: ``approval`` defaults to accepted for existing rows; ``first_seen`` copies ``last_seen``."""
    assert row.approval == 'accepted'
    assert row.first_seen == last_seen
    assert (row.disabled_at, row.accepted_at, row.machine_id_hash, row.hold) == (None, None, None, None)
    assert (row.first_ip, row.enroll_ip, row.name_request_seq) == (None, None, 0)


def _check_new_rows_pending_and_hostname_not_unique(workers):
    """WM-ST-1, WM-NM-2: ``0043`` sets the default to pending and drops the hostname's unique."""
    first = workers.create(hostname='same', name='One', name_key='one')
    second = workers.create(hostname='same', name='Two', name_key='two')
    assert first.approval == second.approval == 'pending'
    assert first.uuid != second.uuid


def _check_name_key_and_machine_id_hash_unique(workers):
    """WM-NM-3, WM-ST-1: a unique index on each."""
    workers.create(hostname='a', name='One', name_key='one', machine_id_hash='f' * 64)
    with pytest.raises(IntegrityError), transaction.atomic():
        workers.create(hostname='b', name='ONE', name_key='one')
    with pytest.raises(IntegrityError), transaction.atomic():
        workers.create(hostname='c', name='Three', name_key='three', machine_id_hash='f' * 64)


def _check_machine_id_hash_null_on_many_rows(workers):
    """WM-ST-1: NULLs are distinct in a unique index."""
    workers.create(hostname='a', name='One', name_key='one')
    workers.create(hostname='b', name='Two', name_key='two')
    assert workers.filter(machine_id_hash__isnull=True).count() == 2


@pytest.mark.django_db(transaction=True)
def test_existing_workers_are_filled_and_the_migrations_reverse(at_0040, subtests):
    named = _seed(at_0040, ['apple', 'banana', LONG_PREFIX + 'a', LONG_PREFIX + 'b', 'a_b', '...'])
    [old] = _seed(at_0040, ['old-node'])
    # MySQL and MariaDB cannot hold two hostnames that differ only in case.
    cased = _seed(at_0040, ['Render', 'render']) if connection.vendor == 'sqlite' else []
    last_seen = at_0040.get_model('workers', 'Worker').objects.get(pk=old).last_seen

    apps = migrate_to(AFTER)
    with subtests.test('every row gets its own uuid and a unique name'):
        _check_own_uuid_and_unique_name(_rows(apps, named))
    with subtests.test('existing rows stay accepted, first_seen is last_seen'):
        _check_old_row_accepted_and_first_seen_is_last_seen(_rows(apps, [old])[0], last_seen)
    with subtests.test('WM-NM-3: names that differ only in case get a suffix'):
        if not cased:
            pytest.skip('SQLite only: MySQL and MariaDB cannot hold two hostnames that differ only in case')
        assert [row.name for row in _rows(apps, cased)] == ['Render', 'render (2)']

    with subtests.test('WM-ST-1: backwards keeps the hostname, forwards again fills the rows again'):
        [row] = _rows(migrate_to(BEFORE), [old])
        assert row.hostname == 'old-node'
        [row] = _rows(migrate_to(AFTER), [old])
        assert (row.name, row.approval) == ('old-node', 'accepted')


@pytest.mark.django_db(transaction=True)
def test_the_constraints_of_the_new_columns(at_0040, subtests):
    workers = migrate_to(AFTER).get_model('workers', 'Worker').objects
    for check in (_check_new_rows_pending_and_hostname_not_unique, _check_name_key_and_machine_id_hash_unique,
                  _check_machine_id_hash_null_on_many_rows):
        with subtests.test(check.__name__):
            workers.all().delete()
            check(workers)
