# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the alert caps the watch enforces (WM-AL-1).  The cutoff
row is read in Python and older rows are deleted by value, so no ``LIMIT``
ever sits inside an ``IN`` subquery (MySQL refuses it).
"""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from workers.models import Notification
from workers.services import worker_watch_cleanup as cleanup

pytestmark = pytest.mark.django_db


def _make(kind, count, acknowledged=()):
    """Create ``count`` alerts of ``kind``, oldest first; ``acknowledged`` lists the indexes to read."""
    base = timezone.now() - timedelta(days=1)
    rows = [Notification(kind=kind, message=f'{kind} {i}', worker_name='w') for i in range(count)]
    Notification.objects.bulk_create(rows)
    made = list(Notification.objects.filter(kind=kind).order_by('pk'))
    for i, row in enumerate(made):
        Notification.objects.filter(pk=row.pk).update(
            created_at=base + timedelta(seconds=i),
            acknowledged_at=base if i in acknowledged else None,
        )
    return made


def test_a_group_keeps_its_newest_alerts_and_drops_the_older_ones():
    made = _make('worker_offline', 5, acknowledged={0, 3})
    assert cleanup._prune_kinds(('worker_offline', 'worker_online'), 3) == 2
    assert set(Notification.objects.values_list('pk', flat=True)) == {m.pk for m in made[2:]}


def test_nothing_is_deleted_at_or_under_the_cap():
    _make('worker_offline', 3)
    assert cleanup._prune_kinds(('worker_offline', 'worker_online'), 3) == 0
    assert Notification.objects.count() == 3


def test_a_pending_flood_leaves_the_offline_alerts_alone():
    offline = _make('worker_offline', 3)
    _make('worker_pending', 105)
    _make('worker_renamed', 3)
    cleanup.prune_notifications()
    assert Notification.objects.filter(kind__in=('worker_pending', 'worker_renamed')).count() == 100
    assert set(Notification.objects.filter(kind='worker_offline').values_list('pk', flat=True)) == {o.pk for o in offline}


def test_the_prune_has_no_limit_inside_a_delete():
    """MySQL refuses ``LIMIT`` in an ``IN`` subquery: only the plain cutoff read may use it."""
    _make('worker_online', 6)
    with CaptureQueriesContext(connection) as queries:
        cleanup._prune_kinds(('worker_offline', 'worker_online'), 4)
    deletes = [q['sql'] for q in queries if q['sql'].startswith('DELETE')]
    assert deletes
    assert not any('LIMIT' in sql or ' IN (SELECT' in sql for sql in deletes)
