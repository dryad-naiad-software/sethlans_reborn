# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The "Add a machine" panel's API: the summary shows the key in its display form and is
never cached (WM-KEY-2); Regenerate can also remove the workers waiting for approval
(WM-KEY-1, WM-ADM-4).
"""

import re

import pytest
from django.contrib.auth import get_user_model

from workers.models import ManagerSettings, Notification, Worker

from .token_admin_helpers import session_client

pytestmark = pytest.mark.django_db
REGENERATE = '/api/auth/regenerate_enrollment_key/'
DISPLAY = re.compile(r'^[0-9A-Z]{4}(-[0-9A-Z]{4}){3}$')


def _worker(make_worker_client, host, approval):
    worker, _client, _token = make_worker_client(host)
    Worker.objects.filter(pk=worker.pk).update(approval=approval)
    return worker


class TestSummary:
    def test_the_key_is_in_display_form_and_the_answer_is_not_cached(self, admin_client):
        """WM-KEY-2."""
        response = admin_client.get('/api/manager/summary/')
        assert response.status_code == 200
        assert DISPLAY.match(response.json()['enrollment_key'])
        assert response['Cache-Control'] == 'no-store'

    def test_a_worker_token_is_403(self, make_worker_client):
        """WM-KEY-2: a worker token is refused (IsAdminSession)."""
        _worker_row, client, _token = make_worker_client('sum-host')
        assert client.get('/api/manager/summary/').status_code == 403


class TestRegenerate:
    def test_without_the_option_it_removes_nobody(self, admin_client, make_worker_client):
        """WM-KEY-1: Workers already enrolled keep working, pending ones too."""
        pending = _worker(make_worker_client, 'p-host', 'pending')
        before = ManagerSettings.objects.get(pk=1).enrollment_key

        response = admin_client.post(REGENERATE, {}, format='json')

        assert response.status_code == 200
        body = response.json()
        assert DISPLAY.match(body['enrollment_key']) and body['removed_pending'] == 0
        assert ManagerSettings.objects.get(pk=1).enrollment_key != before
        assert response['Cache-Control'] == 'no-store'
        assert Worker.objects.filter(pk=pending.pk).exists()

    def test_the_option_removes_only_pending_workers_and_their_alert(self, admin_client, make_worker_client):
        """WM-ADM-4: Also remove the workers waiting for approval."""
        pending = _worker(make_worker_client, 'p-host', 'pending')
        accepted = _worker(make_worker_client, 'a-host', 'accepted')
        Notification.objects.create(kind='worker_pending', worker=pending, worker_name=pending.name)
        user_id = pending.user_id

        response = admin_client.post(REGENERATE, {'remove_pending': True}, format='json')

        assert response.json()['removed_pending'] == 1
        assert not Worker.objects.filter(pk=pending.pk).exists()
        assert Worker.objects.filter(pk=accepted.pk).exists()
        assert not get_user_model().objects.filter(pk=user_id).exists()
        assert Notification.objects.get(kind='worker_pending').acknowledged_at is not None

    def test_a_bad_option_is_400_and_the_key_is_kept(self, admin_client):
        """WM-KEY-1: a refused option rotates nothing."""
        before = ManagerSettings.objects.get(pk=1).enrollment_key
        assert admin_client.post(REGENERATE, {'remove_pending': 'maybe'}, format='json').status_code == 400
        assert ManagerSettings.objects.get(pk=1).enrollment_key == before

    def test_a_worker_accepted_just_before_its_removal_is_kept(self, admin_client, make_worker_client, monkeypatch):
        """WM-ADM-4: the pending state is re-checked under the row lock; the answer counts what was removed."""
        from workers.services import worker_admin

        raced = _worker(make_worker_client, 'raced-host', 'pending')
        real = worker_admin._remove_in_transaction

        def accepted_first(pk, guard=None):
            Worker.objects.filter(pk=pk).update(approval='accepted')
            return real(pk, guard=guard)

        monkeypatch.setattr(worker_admin, '_remove_in_transaction', accepted_first)

        response = admin_client.post(REGENERATE, {'remove_pending': True}, format='json')

        assert response.status_code == 200 and response.json()['removed_pending'] == 0
        assert Worker.objects.get(pk=raced.pk).approval == 'accepted'

    def test_a_database_error_on_one_worker_is_skipped_and_the_key_still_answers(
            self, admin_client, make_worker_client, monkeypatch):
        """WM-ADM-4: a failing removal is logged and skipped; the new key is never lost."""
        from django.db import OperationalError
        from workers.services import worker_admin

        first = _worker(make_worker_client, 'bad-host', 'pending')
        second = _worker(make_worker_client, 'ok-host', 'pending')
        real = worker_admin._remove_in_transaction

        def failing(pk, guard=None):
            if pk == first.pk:
                raise OperationalError('deadlock')
            return real(pk, guard=guard)

        monkeypatch.setattr(worker_admin, '_remove_in_transaction', failing)

        response = admin_client.post(REGENERATE, {'remove_pending': True}, format='json')

        assert response.status_code == 200
        assert DISPLAY.match(response.json()['enrollment_key']) and response.json()['removed_pending'] == 1
        assert Worker.objects.filter(pk=first.pk).exists() and not Worker.objects.filter(pk=second.pk).exists()

    def test_a_session_without_csrf_is_refused(self):
        """WM-ADM-1: session and CSRF."""
        assert session_client('boss', 'pw-12345', True, enforce_csrf=True).post(REGENERATE).status_code == 403
