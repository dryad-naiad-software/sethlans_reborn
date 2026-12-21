# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SI-3: while must_change_password is set, only the sign-in routes answer; tokens of other kinds are refused."""
import uuid

import pytest
from django.urls import resolve
from rest_framework.authtoken.models import Token

from tests.integration.manager.client_token_helpers import bearer, paired_token
from workers.models import Account
from workers.password_change_gate import ALLOWED_URL_NAMES

from .helpers import USER_URL, make_user, make_worker_user, sign_in

pytestmark = pytest.mark.django_db

REFUSED = {'code': 'password_change_required'}


@pytest.mark.parametrize('method, path', [
    pytest.param('get', '/api/auth/csrf/', id='csrf'),
    pytest.param('get', USER_URL, id='user'),
    pytest.param('post', '/api/auth/logout/', id='logout'),
])
def test_the_allowed_routes_answer_by_url_name(method, path):
    """UR-SI-3: csrf, user and logout answer while the change is pending."""
    client = sign_in(make_user('ann', must_change=True))
    assert getattr(client, method)(path).status_code == 200


def test_own_password_route_is_allowed():
    """UR-SI-3: auth/password/ is reached (400 for an empty body, not the 403 of the gate)."""
    client = sign_in(make_user('ann', must_change=True))
    assert client.post('/api/auth/password/', {}, format='json').status_code == 400


def test_the_web_app_page_is_allowed():
    """UR-SI-3: the static web app (the catch-all route) is not refused."""
    client = sign_in(make_user('ann', must_change=True))
    client.raise_request_exception = False  # the page template is not built in the test run
    assert client.get('/account').status_code != 403


def test_allowed_names_are_real_routes():
    """UR-SI-3: every allowed name that is routed resolves, so the list names no typo."""
    from django.urls import NoReverseMatch, reverse
    routed = set()
    for name in ALLOWED_URL_NAMES:
        try:
            routed.add(resolve(reverse(name)).url_name)
        except NoReverseMatch:
            continue
    assert {'auth-csrf', 'auth-login', 'auth-user', 'auth-password', 'auth-logout', 'web-app'} <= routed


@pytest.mark.parametrize('path', [
    pytest.param('/api/projects/', id='api'),
    pytest.param('/api/client-tokens/', id='api-tokens'),
    pytest.param(f'/media/assets/{uuid.uuid4()}/a.png', id='media'),
])
def test_everything_else_is_refused_with_a_coded_403(path):
    """UR-SI-3, UR-SI-6: an API route and /media/ answer 403 password_change_required for the session."""
    client = sign_in(make_user('ann', must_change=True, staff=True))
    response = client.get(path)
    assert response.status_code == 403
    assert response.json()['code'] == REFUSED['code']
    assert response.json()['detail']


def test_a_user_without_the_flag_is_not_refused():
    """UR-SI-3: the gate looks only at the flag."""
    client = sign_in(make_user('ann', staff=True))
    assert client.get('/api/projects/').status_code == 200


def test_client_token_of_a_flagged_account_is_refused():
    """UR-SI-3: ClientTokenAuthentication refuses the tokens of an account that must change its password."""
    user = make_user('ann', staff=True)
    token, _ = paired_token(user)
    assert bearer(token).get('/api/projects/').status_code == 200

    Account.objects.filter(user=user).update(must_change_password=True)
    response = bearer(token).get('/api/projects/')

    assert response.status_code == 403
    assert response.json()['code'] == 'password_change_required'


def test_drf_token_works_for_a_worker_only():
    """UR-SI-3: a DRF Token of an account that is not a worker's is refused like an unknown one
    (no WWW-Authenticate for a Token request, so 403)."""
    from rest_framework.test import APIClient
    person = make_user('boss', staff=True)
    worker = make_worker_user()
    for user, status in ((person, 403), (worker, 200)):
        token = Token.objects.create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        assert client.get('/api/auth/user/').status_code == status, user.username
