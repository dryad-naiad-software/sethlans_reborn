# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the verify code on the list and in the heartbeat
answer (WM-ID-5), and the list's query count.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from sethlans_manager import runtime_state
from workers.services.verify_code import verify_code_for

from .token_admin_helpers import HEARTBEAT_URL, token_key

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _manager_id(monkeypatch):
    monkeypatch.setattr(runtime_state, 'manager_id', '00000000-0000-0000-0000-000000000042')


def test_the_list_and_the_answer_show_the_code_of_the_current_token(admin_client, make_worker_client):
    """WM-ID-5: the same code on the Machines page and in the worker's own answer."""
    worker, client, token = make_worker_client('code-host')
    expected = verify_code_for(token.key, runtime_state.manager_id)

    listed = {row['uuid']: row for row in admin_client.get(HEARTBEAT_URL).json()}
    answered = client.post(HEARTBEAT_URL, {'hostname': 'code-host'}, format='json').json()

    assert listed[str(worker.uuid)]['verify_code'] == expected == answered['verify_code']
    assert len(expected) == 8


def test_a_worker_without_a_token_has_no_code(admin_client, make_worker_client):
    """WM-ID-5: a worker without a token has no verify code."""
    worker, _client, _token = make_worker_client('no-token-host')
    worker.user.auth_token.delete()
    assert token_key(worker) is None

    [row] = [r for r in admin_client.get(HEARTBEAT_URL).json() if r['uuid'] == str(worker.uuid)]

    assert row['verify_code'] is None


def test_the_code_changes_when_the_token_does(admin_client, make_worker_client):
    """WM-ID-5: a re-enrollment gives the admin a new pair to compare."""
    worker, _client, token = make_worker_client('rotate-host')
    first = [r for r in admin_client.get(HEARTBEAT_URL).json() if r['uuid'] == str(worker.uuid)][0]['verify_code']
    token.delete()
    from rest_framework.authtoken.models import Token
    Token.objects.create(user=worker.user)

    second = [r for r in admin_client.get(HEARTBEAT_URL).json() if r['uuid'] == str(worker.uuid)][0]['verify_code']

    assert first != second


def test_the_list_costs_no_query_per_row(admin_client, make_worker_client):
    """WM-ID-5: ``select_related('user__auth_token')`` means the same queries for 2 and for 6 workers."""
    for index in range(2):
        make_worker_client(f'few-{index}')
    admin_client.get(HEARTBEAT_URL)  # warm up the one-time lookups
    with CaptureQueriesContext(connection) as few:
        assert admin_client.get(HEARTBEAT_URL).status_code == 200
    for index in range(4):
        make_worker_client(f'many-{index}')

    with CaptureQueriesContext(connection) as many:
        assert admin_client.get(HEARTBEAT_URL).status_code == 200

    assert len(many) == len(few)
