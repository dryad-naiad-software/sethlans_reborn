# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A browser with no (or an expired) session gets 401, so the web app sends the user to log in (#454).

A role refusal and a CSRF failure keep their 403; worker and client tokens are
proved in ``test_client_token_life.py``.
"""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from .client_token_helpers import PROJECTS_URL

pytestmark = pytest.mark.django_db

# (default-setting viewset, session-only view, @api_view).
SESSION_URLS = [PROJECTS_URL, '/api/client-tokens/', '/api/auth/enrollment_key_notice/']


@pytest.mark.parametrize('url', SESSION_URLS)
def test_anonymous_is_401_with_session_header(url):
    """#454: no credentials at all is 401 and names the ``Session`` scheme."""
    resp = APIClient().get(url)
    assert resp.status_code == 401
    assert resp['WWW-Authenticate'] == 'Session'


def test_flushed_session_is_401(admin_user):
    """#454: an expired session (row gone, browser still sends the dead cookie) is 401, not 403."""
    client = APIClient()
    assert client.login(username='admin', password='testpass123')
    assert client.get(PROJECTS_URL).status_code == 200
    client.session.flush()
    assert client.get(PROJECTS_URL).status_code == 401


def test_logged_in_non_admin_on_admin_endpoint_is_403():
    """#454: a user without the role keeps 403 (the session is fine, the role is not)."""
    get_user_model().objects.create_user('plain-user', password='plain-pass-4541')
    client = APIClient()
    assert client.login(username='plain-user', password='plain-pass-4541')
    resp = client.get('/api/client-tokens/')
    assert resp.status_code == 403
    assert 'WWW-Authenticate' not in resp


def test_missing_csrf_token_is_403(admin_user):
    """#454: a logged-in POST without the CSRF token stays 403 (not turned into a 401)."""
    client = APIClient(enforce_csrf_checks=True)
    assert client.login(username='admin', password='testpass123')
    resp = client.post(PROJECTS_URL, {'name': 'x'}, format='json')
    assert resp.status_code == 403
    assert 'CSRF' in resp.json()['detail']
