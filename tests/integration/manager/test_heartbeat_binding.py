# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for issue #215: ``POST /api/heartbeat/`` must bind the
target worker to the authenticated caller.

A worker token may only heartbeat or re-register its own ``Worker`` row.
The token binds the caller; the body ``hostname`` is only information
(worker management WM-NM-2): it is stored on the caller's own row, never
selects another row, and a malformed one is 400 before any write.  The
non-worker-caller and legitimate-flow cases live in
``test_heartbeat_binding_flows.py``.
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from workers.models import Worker

from .heartbeat_binding_helpers import (
    FULL_REGISTRATION,
    HEARTBEAT_URL,
    make_two_workers,
    snapshot,
)

User = get_user_model()


@pytest.fixture
def two_workers(db, default_version):
    """Two enrolled workers, A (``host-a``) and B (``host-b``)."""
    return make_two_workers()


@pytest.mark.django_db
class TestHostnameIsOnlyInformation:
    """WM-NM-2: the token binds the caller; the body hostname selects no row."""

    def test_other_workers_hostname_changes_only_the_callers_row(self, two_workers):
        """A posting B's hostname updates A's own hostname and never touches B."""
        (worker_a, _, client_a), (worker_b, token_b, _) = two_workers
        before_b = snapshot(worker_b)

        resp = client_a.post(
            HEARTBEAT_URL,
            data={'hostname': 'host-b', 'status': 'RENDERING', 'ui_url': 'https://evil.example:7443'},
            format='json',
        )

        assert resp.status_code == 200
        worker_a.refresh_from_db()
        assert worker_a.hostname == 'host-b'
        assert snapshot(worker_b) == before_b
        assert Token.objects.get(user=worker_b.user).key == token_b.key

    @pytest.mark.parametrize('extra', [{}, FULL_REGISTRATION])
    def test_unknown_hostname_creates_nothing(self, two_workers, extra):
        """No new worker, user or token for a hostname nobody enrolled."""
        (worker_a, _, client_a), _ = two_workers
        user_count, token_count, worker_count = User.objects.count(), Token.objects.count(), Worker.objects.count()

        resp = client_a.post(HEARTBEAT_URL, data={'hostname': 'brand-new-host', **extra}, format='json')

        assert resp.status_code == 200
        worker_a.refresh_from_db()
        assert worker_a.hostname == 'brand-new-host'
        assert (User.objects.count(), Token.objects.count(), Worker.objects.count()) == (
            user_count, token_count, worker_count)

    def test_renamed_machine_keeps_its_row_and_updates_the_hostname(self, two_workers):
        """A renamed computer is no longer told to re-enroll."""
        (worker_a, _, client_a), _ = two_workers

        resp = client_a.post(HEARTBEAT_URL, data={'hostname': 'host-a-renamed', **FULL_REGISTRATION}, format='json')

        assert resp.status_code == 200
        worker_a.refresh_from_db()
        assert worker_a.hostname == 'host-a-renamed'
        assert worker_a.pk == Worker.objects.get(hostname='host-a-renamed').pk

    def test_token_without_worker_row_cannot_register(self, default_version):
        """A token whose user has no Worker row cannot conjure one."""
        user = User.objects.create_user(username='worker_orphan')
        token = Token.objects.create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        resp = client.post(
            HEARTBEAT_URL,
            data={'hostname': 'orphan', **FULL_REGISTRATION},
            format='json',
        )

        assert resp.status_code == 401  # a Token of a user with no Worker row is no credential (UR-SI-3)
        assert not Worker.objects.filter(hostname='orphan').exists()


@pytest.mark.django_db
class TestBadHostnameIsRefusedBeforeAnyWrite:
    """WM-NM-2: a missing or malformed hostname is 400 and nothing is written."""

    @pytest.mark.parametrize('hostname', [
        'host-a ',
        'host-ａ',  # fullwidth latin small letter a
        'host a',
        'x' * 254,
        '',
        None,
        42,
    ], ids=['trailing-space', 'fullwidth', 'inner-space', 'too-long', 'empty', 'null', 'number'])
    @pytest.mark.parametrize('extra', [{}, FULL_REGISTRATION], ids=['plain', 'registration'])
    def test_bad_hostname_is_400_and_writes_nothing(self, two_workers, hostname, extra):
        (worker_a, _, client_a), (worker_b, _, _) = two_workers
        before = {w.pk: snapshot(w) for w in (worker_a, worker_b)}
        hostnames = {w.pk: w.hostname for w in (worker_a, worker_b)}
        worker_count = Worker.objects.count()

        resp = client_a.post(HEARTBEAT_URL, data={'hostname': hostname, **extra}, format='json')

        assert resp.status_code == 400
        assert Worker.objects.count() == worker_count
        for worker in (worker_a, worker_b):
            assert snapshot(worker) == before[worker.pk]
            assert worker.hostname == hostnames[worker.pk]

    def test_a_missing_hostname_key_is_400(self, two_workers):
        (_, _, client_a), _ = two_workers

        assert client_a.post(HEARTBEAT_URL, data={'status': 'IDLE'}, format='json').status_code == 400


@pytest.mark.django_db
class TestNonObjectBody:
    """A JSON body that is not an object is a 400, not a 500."""

    @pytest.mark.parametrize('body', [['host-a'], 'host-a', 42])
    def test_worker_non_object_body_is_400(self, two_workers, body):
        (worker_a, _, client_a), _ = two_workers
        before = snapshot(worker_a)

        resp = client_a.post(HEARTBEAT_URL, data=body, format='json')

        assert resp.status_code == 400
        assert resp.data == {'non_field_errors': [f'Invalid data. Expected a dictionary, but got {type(body).__name__}.']}
        assert snapshot(worker_a) == before

    def test_worker_null_body_is_400(self, two_workers):
        """#666: ``null`` passes the parser as ``None``; the view refuses it."""
        (_, _, client_a), _ = two_workers

        resp = client_a.post(HEARTBEAT_URL, 'null', content_type='application/json')

        assert (resp.status_code, resp.data) == (400, {'detail': 'Expected a JSON object.'})

    def test_non_worker_non_object_body_is_still_403(self, admin_client):
        resp = admin_client.post(HEARTBEAT_URL, data=['x'], format='json')
        assert resp.status_code == 403
