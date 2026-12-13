# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the admin actions on ``/api/heartbeat/<uuid>/``
(WM-ADM-1, WM-ADM-2, WM-NM-7, WM-ST-4): permissions, the state matrix, the
quiet ``offline_since`` of Accept and Enable, Rename, and that no action ever
bumps ``last_seen``.  Disable and Remove are in ``test_worker_disable_remove.py``.
"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from workers.constants import WORKER_STALENESS_SECONDS
from workers.models import Notification, Worker

from .client_token_helpers import bearer, paired_token
from .token_admin_helpers import HEARTBEAT_URL, accept_body, session_client

User = get_user_model()
pytestmark = pytest.mark.django_db
STALE = timedelta(seconds=WORKER_STALENESS_SECONDS + 60)
POST_ACTIONS = ('accept', 'disable', 'enable', 'rename')


def _url(worker, action=''):
    return f'{HEARTBEAT_URL}{worker.uuid}/{action + "/" if action else ""}'


def _call(client, worker, action):
    """Call ``action`` (``destroy`` is the DELETE on the detail route)."""
    if action == 'destroy':
        return client.delete(_url(worker))
    body = {'name': 'Renamed'} if action == 'rename' else accept_body(worker) if action == 'accept' else None
    return client.post(_url(worker, action), body, format='json')


def _accept(client, worker):
    """Accept with the worker's current verify code (WM-ID-5)."""
    return client.post(_url(worker, 'accept'), accept_body(worker), format='json')


@pytest.fixture(autouse=True)
def _manager_id(ready_runtime_state):
    """The verify code needs the manager id."""


@pytest.fixture
def pending(make_worker_client):
    worker, client, _token = make_worker_client('adm-host')
    Worker.objects.filter(pk=worker.pk).update(approval='pending')
    worker.refresh_from_db()
    return worker, client


class TestPermissions:
    """WM-ADM-1: session and CSRF only; a worker token is 403 and a client token 401."""

    @pytest.mark.parametrize('action', [*POST_ACTIONS, 'destroy'])
    def test_a_worker_token_is_403(self, pending, action):
        worker, client = pending
        assert _call(client, worker, action).status_code == 403
        assert Worker.objects.filter(pk=worker.pk).exists()

    @pytest.mark.parametrize('action', [*POST_ACTIONS, 'destroy'])
    def test_a_client_token_is_401(self, pending, admin_user, action):
        worker, _client = pending
        token, _row = paired_token(admin_user)
        assert _call(bearer(token), worker, action).status_code == 401

    @pytest.mark.parametrize('action', [*POST_ACTIONS, 'destroy'])
    def test_anonymous_is_401_and_a_non_staff_session_is_403(self, pending, action):
        worker, _client = pending
        assert _call(APIClient(), worker, action).status_code == 401
        assert _call(session_client('plain', 'pw-12345', False), worker, action).status_code == 403

    def test_a_session_without_the_csrf_token_is_refused(self, pending):
        worker, _client = pending
        client = session_client('boss', 'pw-12345', True, enforce_csrf=True)
        assert client.post(_url(worker, 'accept'), accept_body(worker), format='json').status_code == 403
        worker.refresh_from_db()
        assert worker.approval == 'pending'

    @pytest.mark.parametrize('action', [*POST_ACTIONS, 'destroy'])
    def test_an_unknown_uuid_and_a_pk_are_404(self, pending, admin_client, action):
        worker, _client = pending
        other = Worker(uuid='11111111-2222-4333-8444-555555555555', pk=worker.pk)
        assert _call(admin_client, other, action).status_code == 404
        assert admin_client.post(f'{HEARTBEAT_URL}{worker.pk}/accept/').status_code == 404


class TestAccept:
    def test_accepts_a_pending_worker_and_answers_the_row(self, pending, admin_client, admin_user):
        """WM-ADM-1, WM-ADM-2: pending becomes accepted, with who and when."""
        worker, _client = pending

        response = _accept(admin_client, worker)

        assert response.status_code == 200
        body = response.json()
        assert (body['approval'], body['accepted_by'], body['uuid']) == ('accepted', admin_user.username, str(worker.uuid))
        assert body['accepted_at'] is not None
        assert 'is_active' not in body

    def test_an_accepted_worker_is_unchanged(self, pending, admin_client):
        """WM-ADM-2: accepting an accepted worker is 200 with no change."""
        worker, _client = pending
        _accept(admin_client, worker)
        worker.refresh_from_db()
        first = worker.accepted_at

        assert _accept(admin_client, worker).status_code == 200

        worker.refresh_from_db()
        assert worker.accepted_at == first

    def test_the_disabled_state_is_untouched(self, pending, admin_client):
        """WM-ADM-2: Accept leaves ``disabled_*`` alone."""
        worker, _client = pending
        admin_client.post(_url(worker, 'disable'))

        _accept(admin_client, worker)

        worker.refresh_from_db()
        assert (worker.approval, worker.disabled_at is not None) == ('accepted', True)


class TestQuietOfflineSince:
    """WM-ADM-2: Accept and Enable on a stale worker set ``offline_since`` with no alert."""

    def _stale(self, worker):
        Worker.objects.filter(pk=worker.pk).update(last_seen=timezone.now() - STALE)

    def test_accept_marks_a_stale_worker_offline_quietly(self, pending, admin_client):
        worker, _client = pending
        self._stale(worker)

        _accept(admin_client, worker)

        worker.refresh_from_db()
        assert worker.offline_since is not None
        assert Notification.objects.count() == 0

    def test_accept_leaves_a_fresh_worker_clear(self, pending, admin_client):
        worker, _client = pending
        _accept(admin_client, worker)
        worker.refresh_from_db()
        assert worker.offline_since is None

    def test_enable_marks_a_stale_worker_offline_quietly(self, pending, admin_client):
        worker, _client = pending
        _accept(admin_client, worker)
        admin_client.post(_url(worker, 'disable'))
        self._stale(worker)

        admin_client.post(_url(worker, 'enable'))

        worker.refresh_from_db()
        assert (worker.disabled_at, worker.offline_since is not None) == (None, True)
        assert Notification.objects.count() == 0

    def test_a_still_disabled_worker_is_not_marked(self, pending, admin_client):
        """The watch's predicates: only an eligible worker gets ``offline_since``."""
        worker, _client = pending
        admin_client.post(_url(worker, 'disable'))
        self._stale(worker)

        _accept(admin_client, worker)

        worker.refresh_from_db()
        assert worker.offline_since is None


class TestRename:
    def test_rename_answers_the_row(self, pending, admin_client):
        """WM-NM-7: 200 with the worker; ``name_request_seq`` untouched."""
        worker, _client = pending

        response = admin_client.post(_url(worker, 'rename'), {'name': '  Studio   A  '}, format='json')

        assert response.status_code == 200
        assert response.json()['name'] == 'Studio A'
        worker.refresh_from_db()
        assert (worker.name_key, worker.name_request_seq) == ('studio a', 0)

    def test_a_name_another_worker_uses_is_409_case_insensitively(self, pending, admin_client, make_worker_client):
        """WM-NM-7: no automatic suffix for an explicit rename."""
        worker, _client = pending
        other, _c, _t = make_worker_client('other-host')

        response = admin_client.post(_url(worker, 'rename'), {'name': other.name.upper()}, format='json')

        assert response.status_code == 409
        assert response.json() == {'detail': 'Another worker already uses this name.'}
        worker.refresh_from_db()
        assert worker.name != other.name.upper()

    def test_a_case_only_change_of_its_own_name_is_allowed(self, pending, admin_client):
        """WM-NM-7: a worker may change only the case of its own name."""
        worker, _client = pending
        assert admin_client.post(_url(worker, 'rename'), {'name': worker.name.upper()}, format='json').status_code == 200

    @pytest.mark.parametrize('body', [{'name': ''}, {'name': '...'}, {'name': 'a/b'}, {'name': 'x' * 64},
                                      {'name': 7}, {'name': None}, {}, ['x']],
                             ids=['empty', 'dots', 'slash', 'long', 'number', 'null', 'missing', 'list'])
    def test_an_invalid_name_is_400_with_the_rule(self, pending, admin_client, body):
        """WM-NM-7: an invalid name is 400 and the answer states the rule."""
        worker, _client = pending
        before = worker.name

        response = admin_client.post(_url(worker, 'rename'), body, format='json')

        assert response.status_code == 400
        assert 'worker name' in response.json()['detail'].lower()
        worker.refresh_from_db()
        assert worker.name == before


class TestNoActionBumpsLastSeen:
    @pytest.mark.parametrize('action', ['accept', 'disable', 'enable', 'rename', 'destroy'])
    def test_last_seen_is_untouched(self, pending, admin_client, action):
        """WM-ST-4: an admin write never makes a worker look alive."""
        worker, _client = pending
        old = timezone.now() - STALE
        Worker.objects.filter(pk=worker.pk).update(last_seen=old)

        response = _call(admin_client, worker, action)

        assert response.status_code in (200, 204)
        if action != 'destroy':
            assert Worker.objects.get(pk=worker.pk).last_seen == old
