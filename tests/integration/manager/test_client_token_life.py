# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A client token's life: refused tokens, last use, the connected computers
list, revoke and ``me`` (Blender add-on BA-MGR-5, -7, -8; chunk 1
integration tests 4 and 5).

Tokens are made through the pairing service; the list and revoke use a
session login with CSRF enforced, ``me`` the token itself.
"""
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from shared.version import get_version
from workers.models import ClientToken

from .client_token_helpers import (
    ASSETS_URL, INVALID_TOKEN, JOBS_URL, ME_URL, PROJECTS_URL, TOKENS_URL, bearer, paired_token,
)
from .scene_helpers import STUB_BLEND

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fresh_client_limiters')]


def _revoke(row):
    row.delete()


def _deactivate(row):
    get_user_model().objects.filter(pk=row.user_id).update(is_active=False)


def _get_projects(client, project):
    return client.get(PROJECTS_URL)


def _post_asset(client, project):
    body = {'project': str(project.pk), 'name': 'A', 'blend_file': SimpleUploadedFile('a.blend', STUB_BLEND)}
    return client.post(ASSETS_URL, body, format='multipart')


@pytest.mark.parametrize('spoil, call', [
    (_revoke, _get_projects),
    (_revoke, _post_asset),
    (_deactivate, _get_projects),
], ids=['revoked, GET projects', 'revoked, POST assets', 'user inactive, GET projects'])
def test_a_refused_token_is_401_with_bearer(admin_user, project, scene_roots, spoil, call):
    """BA-MGR-5, -6: a revoked token or an inactive user's token is 401 with ``WWW-Authenticate: Bearer``."""
    token, row = paired_token(admin_user)
    spoil(row)
    resp = call(bearer(token), project)
    assert (resp.status_code, resp.data) == (401, {'detail': INVALID_TOKEN})
    assert resp['WWW-Authenticate'] == 'Bearer'


@pytest.mark.parametrize('header, url', [
    ('Token 0123456789abcdef0123456789abcdef01234567', JOBS_URL),
    (None, PROJECTS_URL),
], ids=['bad DRF token on jobs', 'no Authorization on projects'])
def test_other_callers_keep_their_403(db, header, url):
    """BA-MGR-6: only a ``Bearer`` request gets the Bearer challenge; a worker's bad token stays 403."""
    client = APIClient()
    if header:
        client.credentials(HTTP_AUTHORIZATION=header)
    resp = client.get(url)
    assert resp.status_code == 403
    assert 'WWW-Authenticate' not in resp


def test_last_use_is_written_at_most_once_a_minute(admin_user, pairing_clock):
    """BA-MGR-5: ``last_used_at``/``last_used_ip`` once per 60 s; a bad forwarded address is stored as null."""
    token, row = paired_token(admin_user)
    client = bearer(token)
    start = pairing_clock.now
    assert client.get(PROJECTS_URL).status_code == 200
    pairing_clock.advance(60)
    assert client.get(PROJECTS_URL, HTTP_X_FORWARDED_FOR='198.51.100.4').status_code == 200
    row.refresh_from_db()
    assert (row.last_used_at, row.last_used_ip) == (start, '127.0.0.1')
    pairing_clock.advance(1)
    assert client.get(PROJECTS_URL, HTTP_X_FORWARDED_FOR='not-an-ip').status_code == 200
    row.refresh_from_db()
    assert (row.last_used_at, row.last_used_ip) == (start + timedelta(seconds=61), None)


def test_the_list_shows_the_computers_newest_first(csrf_client, admin_user, pairing_clock):
    """BA-MGR-7: the listed fields, newest first; never the token or its hash."""
    first, _ = paired_token(admin_user, name='Laptop')
    pairing_clock.advance(1)
    second, newest = paired_token(admin_user, name='Studio PC')
    resp = csrf_client.get(TOKENS_URL)
    assert resp.status_code == 200
    assert [row['name'] for row in resp.data] == ['Studio PC', 'Laptop']
    assert resp.data[0] == {
        'id': newest.pk, 'name': 'Studio PC', 'client_kind': 'blender', 'username': 'admin',
        'key_prefix': second[:12], 'client_version': '1.0.0', 'host_version': '4.2.3',
        'created_at': resp.data[0]['created_at'], 'last_used_at': None, 'last_used_ip': None,
    }
    assert first not in repr(resp.data) and second not in repr(resp.data)


def test_revoke_from_the_list(csrf_client, admin_user):
    """BA-MGR-7: DELETE is 204, the token is then 401, and a second DELETE is 404."""
    token, row = paired_token(admin_user)
    assert csrf_client.delete(f'{TOKENS_URL}{row.pk}/').status_code == 204
    assert bearer(token).get(PROJECTS_URL).status_code == 401
    assert csrf_client.delete(f'{TOKENS_URL}{row.pk}/').status_code == 404


def test_me_shows_and_revokes_the_calling_token(admin_user):
    """BA-MGR-8: ``me`` GET answers for the token; ``me`` DELETE revokes it (the add-on's Disconnect)."""
    token, row = paired_token(admin_user, name='Studio PC')
    client = bearer(token)
    shown = client.get(ME_URL)
    assert (shown.status_code, shown.data) == (200, {
        'token_id': row.pk, 'name': 'Studio PC', 'username': 'admin', 'addon_version': get_version(),
    })
    assert client.delete(ME_URL).status_code == 204
    assert not ClientToken.objects.filter(pk=row.pk).exists()
    assert client.get(ME_URL).status_code == 401


def test_me_with_a_session_is_401(csrf_client):
    """BA-MGR-8: ``me`` takes only a client token; a browser session is 401."""
    assert csrf_client.get(ME_URL).status_code == 401
