# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management WM-AL-4: ``/api/notifications/``: permissions, the list
order and page size, the names as their own fields, and each action.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Notification

from .client_token_helpers import bearer, paired_token
from .token_admin_helpers import session_client

pytestmark = pytest.mark.django_db
URL = '/api/notifications/'
EACH = [
    ('get', URL), ('get', URL + 'unread-count/'), ('post', URL + '1/acknowledge/'),
    ('post', URL + 'acknowledge-all/'), ('delete', URL + '1/'), ('post', URL + 'clear-all/'),
]


def _alert(kind='worker_offline', name='Render-1', age=0, **fields):
    row = Notification.objects.create(kind=kind, message=f'{name} has gone offline', worker_name=name, **fields)
    Notification.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(seconds=age))
    row.refresh_from_db()
    return row


class TestPermissions:
    @pytest.mark.parametrize('method, url', EACH)
    def test_a_staff_users_own_drf_token_is_refused(self, admin_user, method, url):
        """Session only (like client-tokens): a bearer-style token never authenticates, whoever owns it."""
        from rest_framework.authtoken.models import Token
        from rest_framework.test import APIClient
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=admin_user).key}')
        assert getattr(client, method)(url).status_code == 403

    @pytest.mark.parametrize('method, url', EACH)
    def test_a_client_token_is_refused(self, admin_user, method, url):
        client = bearer(paired_token(admin_user))
        assert getattr(client, method)(url).status_code == 403

    @pytest.mark.parametrize('method, url', EACH)
    def test_anonymous_is_401_and_a_non_staff_session_is_403(self, method, url):
        from rest_framework.test import APIClient
        assert getattr(APIClient(), method)(url).status_code == 401
        user = session_client('plain', 'pw-plain-1234', is_staff=False)
        assert getattr(user, method)(url).status_code == 403


class TestCsrf:
    """Session writes need the CSRF token (WM-AL-4)."""

    UNSAFE = [('post', 'acknowledge/'), ('post', 'acknowledge-all/'), ('delete', ''), ('post', 'clear-all/')]

    @pytest.mark.parametrize('method, tail', UNSAFE, ids=['acknowledge', 'acknowledge-all', 'delete', 'clear-all'])
    def test_an_unsafe_call_needs_the_csrf_header(self, method, tail):
        row = _alert()
        url = f'{URL}{row.pk}/{tail}' if tail in ('acknowledge/', '') else URL + tail
        client = session_client('csrf-boss', 'pw-12345-x', True, enforce_csrf=True)
        assert getattr(client, method)(url).status_code == 403
        assert Notification.objects.filter(pk=row.pk, acknowledged_at__isnull=True).exists()

        client.get('/api/auth/csrf/')
        token = client.cookies['csrftoken'].value
        assert getattr(client, method)(url, HTTP_X_CSRFTOKEN=token).status_code in (200, 204)


class TestList:
    def test_newest_first_with_the_names_as_their_own_fields(self, admin_client):
        old = _alert(name='Old', age=30)
        new = _alert(kind='worker_renamed', name='New', previous_name='Was', link='/workers/x', age=1)

        body = admin_client.get(URL).json()

        assert [row['id'] for row in body['results']] == [new.pk, old.pk]
        first = body['results'][0]
        assert (first['worker_name'], first['previous_name'], first['kind']) == ('New', 'Was', 'worker_renamed')
        assert first['link'] == '/workers/x'
        assert first['acknowledged'] is False and first['worker_uuid'] is None

    def test_equal_times_fall_back_to_the_id_and_a_page_holds_50(self, admin_client):
        now = timezone.now()
        Notification.objects.bulk_create([Notification(kind='worker_online', message='m', worker_name='w') for _ in range(51)])
        Notification.objects.update(created_at=now)

        page1 = admin_client.get(URL).json()
        page2 = admin_client.get(URL + '?page=2').json()

        ids = [row['id'] for row in page1['results']] + [row['id'] for row in page2['results']]
        assert (page1['count'], len(page1['results']), len(page2['results'])) == (51, 50, 1)
        assert ids == sorted(ids, reverse=True)


class TestActions:
    def test_unread_count_counts_only_unacknowledged(self, admin_client):
        _alert()
        _alert(acknowledged_at=timezone.now())
        assert admin_client.get(URL + 'unread-count/').json() == {'count': 1}

    def test_acknowledge_marks_one_and_keeps_the_first_time(self, admin_client):
        row = _alert()
        other = _alert(name='Other')
        first = admin_client.post(f'{URL}{row.pk}/acknowledge/').json()
        again = admin_client.post(f'{URL}{row.pk}/acknowledge/').json()
        assert first['acknowledged'] is True
        assert again['acknowledged_at'] == first['acknowledged_at']
        other.refresh_from_db()
        assert other.acknowledged_at is None
        assert admin_client.post(URL + '999999/acknowledge/').status_code == 404

    def test_acknowledging_an_alert_cleared_in_between_is_404(self, admin_client, monkeypatch):
        """The re-read after the update finds the row gone (clear-all or the prune ran): 404, not a 500."""
        row = _alert()
        real = Notification.objects.filter

        def clear_after_the_update(*args, **kwargs):
            result = real(*args, **kwargs)
            if kwargs.get('acknowledged_at__isnull') is True:
                real(pk=row.pk).delete()
            return result
        monkeypatch.setattr(Notification.objects, 'filter', clear_after_the_update)
        assert admin_client.post(f'{URL}{row.pk}/acknowledge/').status_code == 404

    def test_acknowledge_all(self, admin_client):
        _alert()
        _alert()
        assert admin_client.post(URL + 'acknowledge-all/').json() == {'acknowledged': 2}
        assert Notification.objects.filter(acknowledged_at__isnull=True).count() == 0

    def test_delete_one_and_clear_all(self, admin_client):
        keep, drop = _alert(name='Keep'), _alert(name='Drop')
        assert admin_client.delete(f'{URL}{drop.pk}/').status_code == 204
        assert admin_client.delete(f'{URL}{drop.pk}/').status_code == 404
        assert list(Notification.objects.values_list('pk', flat=True)) == [keep.pk]
        assert admin_client.post(URL + 'clear-all/').json() == {'deleted': 1}
        assert not Notification.objects.exists()

    def test_the_worker_uuid_is_listed_while_the_worker_exists(self, admin_client, make_worker_client):
        worker, _client, _token = make_worker_client('uuid-host')
        _alert(worker=worker)
        assert admin_client.get(URL).json()['results'][0]['worker_uuid'] == str(worker.uuid)


class TestSchema:
    def test_the_bodyless_posts_declare_no_request_body(self, admin_client):
        paths = admin_client.get('/api/schema/?format=json').json()['paths']
        for path in ('acknowledge-all/', 'clear-all/', '{id}/acknowledge/'):
            assert 'requestBody' not in paths[f'/api/notifications/{path}']['post']
