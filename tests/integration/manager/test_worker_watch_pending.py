# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the watch's stale-pending clean-up (WM-ENR-4) and that Remove
closes the worker's open waiting alert (WM-AL-1).  Driven with ``run_once``; nothing sleeps.
"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from workers.models import Notification, Worker
from workers.services import worker_admin, worker_watch

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture(autouse=True)
def _watch_state():
    worker_watch.reset_for_tests()
    yield
    worker_watch.reset_for_tests()


def _age(worker, delta, **fields):
    Worker.objects.filter(pk=worker.pk).update(last_seen=timezone.now() - delta, **fields)
    worker.refresh_from_db()
    return worker


class TestStalePendingCleanup:
    """WM-ENR-4: pending workers silent for 7 days are removed under their lock."""

    def _pending(self, make_worker_client, name, days):
        worker, _client, _token = make_worker_client(name)
        return _age(worker, timedelta(days=days), approval='pending')

    def test_a_pending_worker_silent_for_eight_days_is_removed_with_its_user(self, make_worker_client):
        worker = self._pending(make_worker_client, 'gone', 8)
        user_pk = worker.user_id
        worker_watch.run_once()
        assert not Worker.objects.filter(pk=worker.pk).exists()
        assert not User.objects.filter(pk=user_pk).exists()

    def test_recent_pending_and_stale_accepted_workers_stay(self, make_worker_client):
        recent = self._pending(make_worker_client, 'recent', 6)
        accepted, _client, _token = make_worker_client('long-offline')
        _age(accepted, timedelta(days=30))
        worker_watch.run_once()
        assert Worker.objects.filter(pk__in=[recent.pk, accepted.pk]).count() == 2

    def test_a_worker_accepted_or_heard_from_meanwhile_is_not_removed(self, make_worker_client):
        """The re-check under the Worker lock (the listing is only a hint)."""
        worker = self._pending(make_worker_client, 'late', 8)
        stale_before = timezone.now() - timedelta(days=7)
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        assert worker_admin.remove_if_stale_pending(worker.pk, stale_before) is False
        Worker.objects.filter(pk=worker.pk).update(approval='pending', last_seen=timezone.now())
        assert worker_admin.remove_if_stale_pending(worker.pk, stale_before) is False
        assert Worker.objects.filter(pk=worker.pk).exists()

    def test_a_missing_row_is_not_an_error(self):
        assert worker_admin.remove_if_stale_pending(999999, timezone.now()) is False


class TestRemoveAcknowledgesThePendingAlert:
    """Remove (admin Remove and the stale-pending clean-up) closes the worker's open waiting alert."""

    @pytest.mark.parametrize('path', ['admin-remove', 'stale-cleanup'])
    def test_the_open_pending_alert_is_acknowledged_before_the_delete(self, make_worker_client, admin_user, path):
        worker, _client, _token = make_worker_client('waiting')
        _age(worker, timedelta(days=8), approval='pending')
        other, _c, _t = make_worker_client('other-waiting')
        Worker.objects.filter(pk=other.pk).update(approval='pending')
        mine = Notification.objects.create(kind='worker_pending', message='m', worker_name='w', worker=worker)
        theirs = Notification.objects.create(kind='worker_pending', message='m', worker_name='o', worker=other)

        if path == 'admin-remove':
            assert worker_admin.remove(worker.pk, admin_user) is True
        else:
            worker_watch.run_once()

        assert not Worker.objects.filter(pk=worker.pk).exists()
        mine.refresh_from_db()
        theirs.refresh_from_db()
        assert mine.acknowledged_at is not None and mine.worker_id is None
        assert theirs.acknowledged_at is None
