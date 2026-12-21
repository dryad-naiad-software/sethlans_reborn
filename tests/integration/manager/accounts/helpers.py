# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Not a test module. Accounts of every kind and a browser-like client (users and roles).
"""
import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.middleware.csrf import _get_new_csrf_string
from rest_framework.test import APIClient

from workers.account_names import username_key
from workers.models import Account, AccountApproval, Project, SupportedBlenderVersion, Worker

PASSWORD = 'correct-horse-battery-9'

# For a test whose premise is two users whose names differ only by case. MySQL and MariaDB
# compare auth_user.username without case (their default collations are case-insensitive), so
# such users cannot exist there; SQLite and PostgreSQL compare it with case.
needs_case_distinct_usernames = pytest.mark.skipif(
    connection.vendor == 'mysql',
    reason="MySQL and MariaDB compare usernames without case: 'Ann' and 'ann' cannot both exist there")
LOGIN_URL = '/api/auth/login/'
USER_URL = '/api/auth/user/'
PASSWORD_URL = '/api/auth/password/'


def make_user(username, *, staff=False, active=True, approval=AccountApproval.APPROVED, account=True,
              password=PASSWORD, must_change=False, may_send_unreal=False):
    """A user with the given flags and (by default) an ``Account`` row."""
    User = get_user_model()
    user = User.objects.create_user(username=username, password=password, is_staff=staff, is_superuser=staff,
                                    is_active=active)
    if account:
        Account.objects.create(user=user, username_key=username_key(username), approval=approval,
                               must_change_password=must_change, may_send_unreal=may_send_unreal)
    return user


def make_worker_user(username='worker_box', *, staff=False, account=False):
    """A worker agent's service user (unusable password, ``worker_profile``)."""
    User = get_user_model()
    user = User.objects.create_user(username=username, is_staff=staff)
    user.set_unusable_password()
    user.save()
    Worker.objects.create(hostname=username, user=user)
    if account:
        Account.objects.create(user=user, username_key=username_key(username))
    return user


def browser(enforce=True):
    """An ``APIClient`` that carries a CSRF cookie and header, as the web app does."""
    client = APIClient(enforce_csrf_checks=enforce)
    token = _get_new_csrf_string()
    client.cookies['csrftoken'] = token
    client.credentials(HTTP_X_CSRFTOKEN=token)
    return client


def sign_in(user, password=PASSWORD):
    """A browser client with a real session for ``user``."""
    client = browser()
    response = client.post(LOGIN_URL, {'username': user.username, 'password': password}, format='json')
    assert response.status_code == 200, response.content
    client.credentials(HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value)  # sign in rotates the token
    return client


def make_project(owner, name='AnnProject'):
    """A Blender project of ``owner`` (``None`` for none)."""
    version, _ = SupportedBlenderVersion.objects.get_or_create(
        series='4.2', defaults={'resolved_version': '4.2.19', 'is_default': True})
    return Project.objects.create(name=name, owner=owner, blender_version=version)


def client_token_client(user, kind):
    """An ``APIClient`` with a connected computer's token of ``kind`` ('blender' or 'unreal') for ``user``."""
    from workers.models import ClientKind
    from workers.services import client_pairing
    code, _ = client_pairing.create_code(user, kind)
    issued = client_pairing.redeem_code(
        code=client_pairing.normalize_code(code), client_kind=ClientKind(kind), computer_name='Studio PC',
        client_version='1.0.0', host_version='4.2.3' if kind == 'blender' else '5.8.4-58902052')
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {issued.token}')
    return client


# For a test that needs real row locks and two connections (PostgreSQL, MySQL, MariaDB).
needs_row_locks = pytest.mark.skipif(
    not connection.features.has_select_for_update, reason="needs row locks (not SQLite) and a second connection")
