# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Migrations ``0041``-``0043`` (worker management WM-ST-1, WM-NM-1, WM-NM-3, WM-NM-4).

Existing workers are enrolled before approval existed: they stay ``accepted``,
each gets its own uuid, a unique name made from its hostname (with the
suffix rule) and ``first_seen`` copied from ``last_seen``; new rows are
``pending``; the hostname stops being unique; and the whole round trip
works backwards.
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


@pytest.mark.django_db(transaction=True)
class TestFill:

    def test_every_row_gets_its_own_uuid_and_a_unique_name(self, at_0040):
        """WM-NM-1, WM-NM-4: no shared uuid; the cut can make two names equal, so the second is suffixed."""
        hostnames = ['apple', 'banana', LONG_PREFIX + 'a', LONG_PREFIX + 'b', 'a_b', '...']
        pks = _seed(at_0040, hostnames)
        apps = migrate_to(AFTER)
        rows = list(apps.get_model('workers', 'Worker').objects.filter(pk__in=pks).order_by('pk'))
        assert len({row.uuid for row in rows}) == len(rows)
        assert [row.name for row in rows] == [
            'apple', 'banana', LONG_PREFIX, LONG_PREFIX[:59] + ' (2)', 'a_b', 'worker']
        assert all(row.name_key == row.name.casefold() for row in rows)

    def test_names_that_differ_only_in_case_get_a_suffix_on_sqlite(self, at_0040):
        """WM-NM-3: MySQL and MariaDB cannot hold two hostnames that differ only in case, so SQLite only."""
        if connection.vendor != 'sqlite':
            pytest.skip('hostnames were unique case-insensitively on this database')
        pks = _seed(at_0040, ['Render', 'render'])
        apps = migrate_to(AFTER)
        rows = apps.get_model('workers', 'Worker').objects.filter(pk__in=pks).order_by('pk')
        assert [row.name for row in rows] == ['Render', 'render (2)']

    def test_existing_rows_stay_accepted_and_first_seen_is_last_seen(self, at_0040):
        """WM-ST-1: ``approval`` defaults to accepted for existing rows; ``first_seen`` copies ``last_seen``."""
        pks = _seed(at_0040, ['old-node'])
        before = at_0040.get_model('workers', 'Worker').objects.get(pk=pks[0]).last_seen
        apps = migrate_to(AFTER)
        row = apps.get_model('workers', 'Worker').objects.get(pk=pks[0])
        assert row.approval == 'accepted'
        assert row.first_seen == before
        assert (row.disabled_at, row.accepted_at, row.machine_id_hash, row.hold) == (None, None, None, None)
        assert (row.first_ip, row.enroll_ip, row.name_request_seq) == (None, None, 0)


@pytest.mark.django_db(transaction=True)
class TestConstraints:

    def test_new_rows_are_pending_and_the_hostname_is_not_unique(self, at_0040):
        """WM-ST-1, WM-NM-2: ``0043`` sets the default to pending and drops the hostname's unique."""
        apps = migrate_to(AFTER)
        workers = apps.get_model('workers', 'Worker').objects
        first = workers.create(hostname='same', name='One', name_key='one')
        second = workers.create(hostname='same', name='Two', name_key='two')
        assert first.approval == second.approval == 'pending'
        assert first.uuid != second.uuid

    def test_name_key_and_machine_id_hash_are_unique(self, at_0040):
        """WM-NM-3, WM-ST-1: a unique index on each."""
        workers = migrate_to(AFTER).get_model('workers', 'Worker').objects
        workers.create(hostname='a', name='One', name_key='one', machine_id_hash='f' * 64)
        with pytest.raises(IntegrityError), transaction.atomic():
            workers.create(hostname='b', name='ONE', name_key='one')
        with pytest.raises(IntegrityError), transaction.atomic():
            workers.create(hostname='c', name='Three', name_key='three', machine_id_hash='f' * 64)

    def test_machine_id_hash_may_be_null_on_many_rows(self, at_0040):
        """WM-ST-1: NULLs are distinct in a unique index."""
        workers = migrate_to(AFTER).get_model('workers', 'Worker').objects
        workers.create(hostname='a', name='One', name_key='one')
        workers.create(hostname='b', name='Two', name_key='two')
        assert workers.filter(machine_id_hash__isnull=True).count() == 2


@pytest.mark.django_db(transaction=True)
class TestRoundTrip:

    def test_backwards_and_forwards_again_keeps_the_hostname(self, at_0040):
        """WM-ST-1: the three migrations reverse; a second forward run fills the rows again."""
        pks = _seed(at_0040, ['round-trip'])
        migrate_to(AFTER)
        apps = migrate_to(BEFORE)
        assert apps.get_model('workers', 'Worker').objects.get(pk=pks[0]).hostname == 'round-trip'
        apps = migrate_to(AFTER)
        row = apps.get_model('workers', 'Worker').objects.get(pk=pks[0])
        assert (row.name, row.approval) == ('round-trip', 'accepted')
