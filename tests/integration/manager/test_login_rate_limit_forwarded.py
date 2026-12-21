# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The login rate limit keys on the address Caddy saw, not on a header a local caller sends (issue #420)."""

import pytest
from rest_framework.test import APIClient

from shared import proxy_trust

LOGIN_URL = '/api/auth/login/'
SECRET = 'secret-of-this-start'


@pytest.fixture(autouse=True)
def _reset_login_rate_limiter():
    from workers.views.auth import _login_rate_limiter
    with _login_rate_limiter._lock:
        _login_rate_limiter._attempts.clear()


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv(proxy_trust.SECRET_ENV, SECRET)


def _fail_login(client, **extra):
    return client.post(LOGIN_URL, data={'username': 'nobody', 'password': 'wrong'}, format='json', **extra)


@pytest.mark.django_db
def test_a_changing_forwarded_header_does_not_get_around_the_limit(configured):
    """#420: a direct caller (no secret) is limited by its real address, whatever it forwards."""
    client = APIClient()
    for n in range(10):
        assert _fail_login(client, HTTP_X_FORWARDED_FOR=f'198.51.100.{n}').status_code == 401
    assert _fail_login(client, HTTP_X_FORWARDED_FOR='198.51.100.99').status_code == 429


@pytest.mark.django_db
def test_behind_caddy_each_client_has_its_own_bucket(configured):
    """#420: with the secret, the forwarded address picks the bucket: one client is blocked, another is not."""
    client = APIClient()
    via_caddy = {proxy_trust.SECRET_META_KEY: SECRET}
    for _ in range(10):
        assert _fail_login(client, HTTP_X_FORWARDED_FOR='203.0.113.5', **via_caddy).status_code == 401
    assert _fail_login(client, HTTP_X_FORWARDED_FOR='203.0.113.5', **via_caddy).status_code == 429
    assert _fail_login(client, HTTP_X_FORWARDED_FOR='203.0.113.6', **via_caddy).status_code == 401
