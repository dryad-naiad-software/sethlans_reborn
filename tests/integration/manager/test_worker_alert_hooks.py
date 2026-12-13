# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the heartbeat's back-online hook (WM-AL-3) and the
renamed-alert update that must not reopen an acknowledged alert (WM-AL-1).
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Notification, Worker
from workers.views import heartbeat_worker_state
from workers.services import name_requests

from .token_admin_helpers import HEARTBEAT_URL

pytestmark = pytest.mark.django_db
REGISTRATION = {'os': 'Linux', 'ip_address': '10.0.0.5', 'available_tools': {}}


@pytest.fixture
def offline(make_worker_client):
    """``(worker, post)``: an accepted worker the watch marked offline."""
    worker, client, _token = make_worker_client('back-host')
    Worker.objects.filter(pk=worker.pk).update(offline_since=timezone.now() - timedelta(minutes=5))

    def post(**body):
        body.setdefault('hostname', worker.hostname)
        return client.post(HEARTBEAT_URL, body, format='json')
    return worker, post


class TestBackOnline:
    @pytest.mark.parametrize('extra', [{}, REGISTRATION], ids=['periodic', 'registration'])
    def test_an_eligible_worker_clears_offline_since_and_raises_one_alert(self, offline, extra):
        """WM-AL-3: both handlers; the alert names the worker and links its uuid."""
        worker, post = offline

        assert post(**extra).status_code == 200
        assert post(**extra).status_code == 200  # the next beat finds it already clear

        worker.refresh_from_db()
        assert worker.offline_since is None
        alert = Notification.objects.get()
        assert alert.kind == 'worker_online'
        assert alert.message == f'{worker.name} is back online'
        assert (alert.worker_name, alert.link) == (worker.name, f'/workers/{worker.uuid}')

    @pytest.mark.parametrize('state', [{'approval': 'pending'}, {'disabled_at': timezone.now()}], ids=['pending', 'disabled'])
    def test_pending_and_disabled_workers_clear_it_silently(self, offline, state):
        worker, post = offline
        Worker.objects.filter(pk=worker.pk).update(**state)

        assert post().status_code == 200

        worker.refresh_from_db()
        assert worker.offline_since is None
        assert not Notification.objects.exists()

    def test_a_failing_alert_does_not_fail_the_heartbeat_and_the_next_one_retries(self, offline, monkeypatch):
        """WM-AL-3: the clear and the alert are one transaction; on a database error both roll back."""
        from django.db import DatabaseError
        worker, post = offline
        monkeypatch.setattr(
            heartbeat_worker_state, 'raise_worker_alert', lambda *a: (_ for _ in ()).throw(DatabaseError('down')))
        assert post().status_code == 200
        worker.refresh_from_db()
        assert worker.offline_since is not None and not Notification.objects.exists()

        monkeypatch.undo()
        assert post().status_code == 200
        worker.refresh_from_db()
        assert worker.offline_since is None
        assert Notification.objects.get().kind == 'worker_online'

    def test_a_worker_that_was_never_offline_raises_nothing(self, make_worker_client):
        worker, client, _token = make_worker_client('steady')
        assert client.post(HEARTBEAT_URL, {'hostname': worker.hostname}, format='json').status_code == 200
        assert not Notification.objects.exists()


class TestRenamedAlertRace:
    """The open alert is updated only while it is still open (closes a race with acknowledge)."""

    def test_an_alert_acknowledged_in_between_is_not_reopened_and_a_new_one_is_raised(self, make_worker_client, monkeypatch):
        worker, _client, _token = make_worker_client('renamer')
        first = Notification.objects.create(
            kind='worker_renamed', message='a renamed itself to b', worker_name='b', previous_name='a', worker=worker,
        )
        real_filter = Notification.objects.filter
        acknowledged = []

        def acknowledge_after_the_read(*args, **kwargs):
            result = real_filter(*args, **kwargs)
            if kwargs.get('acknowledged_at__isnull') is True and not acknowledged:
                acknowledged.append(real_filter(pk=first.pk).update(acknowledged_at=timezone.now()))
            return result
        monkeypatch.setattr(Notification.objects, 'filter', acknowledge_after_the_read)

        name_requests.raise_renamed_alert(worker, 'b', 'c')

        monkeypatch.undo()
        first.refresh_from_db()
        assert first.acknowledged_at is not None
        assert (first.worker_name, first.message) == ('b', 'a renamed itself to b')  # untouched
        fresh = Notification.objects.exclude(pk=first.pk).get()
        assert fresh.message == 'b renamed itself to c'  # matches its own previous_name, not the merged text
        assert (fresh.previous_name, fresh.worker_name, fresh.acknowledged_at) == ('b', 'c', None)
