# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The page password's failure limit is keyed on the real client address (issue #561).

A program on this host can talk straight to the loopback listener and send any
``X-Forwarded-For``; the address counts only with Caddy's per-start secret.
"""
import pytest

from sethlans_worker_agent.web_ui import auth, proxy_secret
from shared import proxy_trust

LOCAL = '127.0.0.1'


@pytest.fixture
def started():
    """The page's secret as ``start_server`` makes it; forgotten after."""
    secret = proxy_secret.start_new()
    yield secret
    proxy_secret.clear()


def _check(password, forwarded, secret=None):
    environ = {'HTTP_AUTHORIZATION': f'Bearer {password}', 'REMOTE_ADDR': LOCAL, 'HTTP_X_FORWARDED_FOR': forwarded}
    if secret is not None:
        environ[proxy_trust.SECRET_META_KEY] = secret
    return auth.check_bearer(environ)


def _spoofed_guesses(secret=None):
    return [_check('wrong', f'203.0.113.{n}', secret) for n in range(11)]


def test_a_changing_forwarded_address_does_not_escape_the_limit(page_password, started):
    """#561: a direct caller without the secret is limited by its socket address, whatever it forwards."""
    assert _spoofed_guesses() == [auth.BAD] * 10 + [auth.LIMITED]


def test_the_right_secret_counts_each_forwarded_client_on_its_own(page_password, started):
    """#561: behind Caddy one LAN client's failures do not lock out another or the local address."""
    for _ in range(10):
        assert _check('wrong', '203.0.113.7', started) == auth.BAD
    assert _check(page_password, '203.0.113.7', started) == auth.LIMITED
    assert _check(page_password, '203.0.113.8', started) == auth.OK
    assert auth.check_bearer({'HTTP_AUTHORIZATION': f'Bearer {page_password}', 'REMOTE_ADDR': LOCAL}) == auth.OK


def test_a_new_start_makes_a_new_secret_and_stopping_forgets_it():
    """#561: the secret is per start, and stopping the page forgets it."""
    first = proxy_secret.start_new()
    second = proxy_secret.start_new()
    try:
        assert first != second and proxy_secret.current() == second
    finally:
        proxy_secret.clear()
    assert proxy_secret.current() == ''
