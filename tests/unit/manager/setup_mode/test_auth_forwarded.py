# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The setup token limit is keyed on the real client address (issue #561).

A program on this host can talk straight to the loopback listener and send any
``X-Forwarded-For``; the address counts only with Caddy's per-start secret.
"""
from shared import proxy_trust
from tests.unit.manager.setup_mode._helpers import TOKEN

AUTH = "/api/setup/auth/"
SECRET = "per-start-secret-for-setup"


def _try(client, forwarded, secret=None, token="wrong"):
    extra = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_FORWARDED_FOR": forwarded}
    if secret is not None:
        extra[proxy_trust.SECRET_META_KEY] = secret
    return client.post(AUTH, {"token": token}, content_type="application/json", **extra)


def _spoofed_guesses(client, secret=None):
    return [_try(client, f"203.0.113.{n}", secret).status_code for n in range(11)]


def test_a_changing_forwarded_address_does_not_escape_the_limit(setup_client, monkeypatch):
    """#561: with a secret configured, a direct caller without it is limited by its socket address."""
    monkeypatch.setenv(proxy_trust.SECRET_ENV, SECRET)
    assert _spoofed_guesses(setup_client) == [403] * 10 + [429]


def test_the_right_secret_counts_each_forwarded_client_on_its_own(setup_client, monkeypatch):
    """#561: behind Caddy one LAN client's failures do not lock out another."""
    monkeypatch.setenv(proxy_trust.SECRET_ENV, SECRET)
    for _ in range(10):
        assert _try(setup_client, "203.0.113.7", SECRET).status_code == 403
    assert _try(setup_client, "203.0.113.7", SECRET, token=TOKEN).status_code == 429
    assert _try(setup_client, "203.0.113.8", SECRET, token=TOKEN).status_code == 200
