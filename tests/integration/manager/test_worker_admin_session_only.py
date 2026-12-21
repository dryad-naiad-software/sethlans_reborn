# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The admin actions of the worker pages take a session with CSRF, never a DRF Token
(WM-ADM-1), Accept carries the verify code (WM-ADM-1, WM-ID-5), and Revoke and
Force re-enroll lock the Worker row before deleting tokens (WM-ID-3).
"""

from types import SimpleNamespace

import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from workers.client_token_auth import ClientTokenAuthentication
from workers.models import Worker
from workers.permissions import IsAdminSession

from .token_admin_helpers import HEARTBEAT_URL, TOKEN_ACTIONS, accept_body, action_url, token_key

pytestmark = pytest.mark.django_db
BAD_CODE = 'ZZZZ2222'


@pytest.fixture(autouse=True)
def _manager_id(ready_runtime_state):
    """The verify code needs the manager id."""


@pytest.fixture
def pending(make_worker_client):
    worker, _client, _token = make_worker_client('code-host')
    Worker.objects.filter(pk=worker.pk).update(approval='pending')
    worker.refresh_from_db()
    return worker


def _accept(client, worker, body):
    return client.post(f'{HEARTBEAT_URL}{worker.uuid}/accept/', body, format='json')


class TestStaffTokenRefused:
    """WM-ADM-1, UR-SI-3: a staff user's own DRF Token is refused on every admin action (no CSRF path)."""

    @pytest.fixture
    def staff_token_client(self, admin_user):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=admin_user).key}')
        return client

    @pytest.mark.parametrize('action', ['accept', 'disable', 'enable', 'rename', 'revoke_token', 'force_reenroll'])
    def test_post_actions_are_refused(self, pending, staff_token_client, action):
        before = token_key(pending)
        response = staff_token_client.post(f'{HEARTBEAT_URL}{pending.uuid}/{action}/', {'name': 'x'}, format='json')
        assert response.status_code == 401
        pending.refresh_from_db()
        assert (pending.approval, pending.name != 'x', token_key(pending)) == ('pending', True, before)

    def test_list_and_remove_are_refused(self, pending, staff_token_client):
        assert staff_token_client.get(HEARTBEAT_URL).status_code == 401
        assert staff_token_client.delete(f'{HEARTBEAT_URL}{pending.uuid}/').status_code == 401
        assert Worker.objects.filter(pk=pending.pk).exists()


def test_a_staff_users_client_token_is_refused_by_the_permission(admin_user):
    """WM-ADM-1: only a succeeded session authenticator passes; a client (``sbt_``) token never does."""
    request = SimpleNamespace(user=admin_user, auth=None, successful_authenticator=ClientTokenAuthentication())
    assert IsAdminSession().has_permission(request, None) is False
    request.successful_authenticator = None
    assert IsAdminSession().has_permission(request, None) is False


class TestAcceptVerifyCode:
    """WM-ADM-1, WM-ID-5: Accept names the code the admin saw."""

    def test_a_current_code_accepts_in_any_case(self, pending, admin_client):
        code = accept_body(pending)['verify_code']
        response = _accept(admin_client, pending, {'verify_code': code.lower()})
        assert response.status_code == 200
        assert response.json()['approval'] == 'accepted'

    def test_another_code_is_409_and_the_row_stays_pending(self, pending, admin_client):
        response = _accept(admin_client, pending, {'verify_code': BAD_CODE})
        assert response.status_code == 409
        assert 'verify code changed' in response.json()['detail']
        pending.refresh_from_db()
        assert pending.approval == 'pending'

    def test_a_code_from_before_a_new_token_is_409(self, pending, admin_client):
        """The race of WM-ID-5: the worker enrolled again between the check and the click."""
        body = accept_body(pending)
        Token.objects.filter(user=pending.user).delete()
        Token.objects.create(user=pending.user)
        assert _accept(admin_client, pending, body).status_code == 409

    def test_a_row_without_a_token_is_409(self, pending, admin_client):
        body = accept_body(pending)
        Token.objects.filter(user=pending.user).delete()
        assert _accept(admin_client, pending, body).status_code == 409

    @pytest.mark.parametrize('body', [
        None, {}, {'verify_code': ''}, {'verify_code': 'short'}, {'verify_code': 'ABCD-2345'},
        {'verify_code': 'ILOU2345'}, {'verify_code': ['ABCD2345']},
    ], ids=['none', 'empty', 'blank', 'short', 'hyphen', 'not-crockford', 'list'])
    def test_a_missing_or_malformed_code_is_400_with_a_detail(self, pending, admin_client, body):
        """WM-ID-5: I, L, O and U are not in the alphabet, so such a code is 400, never 409."""
        response = _accept(admin_client, pending, body)
        assert response.status_code == 400
        assert list(response.json()) == ['detail']

    def test_an_accepted_worker_needs_no_matching_code(self, pending, admin_client):
        """Decision: the code guards the approval; an accepted row is a 200 no-op for any well-formed code."""
        assert _accept(admin_client, pending, accept_body(pending)).status_code == 200
        pending.refresh_from_db()
        accepted_at = pending.accepted_at
        assert _accept(admin_client, pending, {'verify_code': BAD_CODE}).status_code == 200
        pending.refresh_from_db()
        assert pending.accepted_at == accepted_at


def _statements_in_the_view_block(request_call):
    """Run *request_call*; return ``[(kind, savepoints)]`` of the SQL run inside the view's own atomic block.

    The test database is already in a transaction, so a block of the view shows as one more savepoint:
    only statements run with more savepoints than the baseline count, and the outermost savepoint id (a
    delete opens a nested one of its own) tells two blocks apart.  A kind is ``select|update|delete`` plus the table name.
    """
    from django.db import connection

    baseline = len(connection.savepoint_ids)
    seen = []

    def wrapper(execute, sql, params, many, context):
        if len(connection.savepoint_ids) > baseline:
            table = 'worker' if 'workers_worker' in sql else 'token' if 'authtoken_token' in sql else 'other'
            seen.append((sql.split()[0].lower() + ' ' + table, tuple(connection.savepoint_ids[:baseline + 1])))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(wrapper):
        request_call()
    return [entry for entry in seen if not entry[0].endswith('other')]


class TestRowLocksAreTakenInTheSameBlock:
    """WM-ID-3, WM-ID-5: the Worker row is read for update first, in the block that then changes it."""

    @pytest.mark.parametrize('action', TOKEN_ACTIONS)
    def test_revoke_locks_the_worker_before_deleting_its_tokens_in_one_block(self, pending, admin_client, action):
        statements = _statements_in_the_view_block(lambda: admin_client.post(action_url(pending, action)))

        assert [kind for kind, _ in statements][:2] == ['select worker', 'delete token']
        assert len({blocks for _, blocks in statements}) == 1
        assert token_key(pending) is None

    def test_accept_locks_reads_the_token_then_updates_in_one_block(self, pending, admin_client):
        body = accept_body(pending)
        statements = _statements_in_the_view_block(lambda: _accept(admin_client, pending, body))

        assert [kind for kind, _ in statements][:3] == ['select worker', 'select token', 'update worker']
        assert len({blocks for _, blocks in statements[:3]}) == 1
        pending.refresh_from_db()
        assert pending.approval == 'accepted'
