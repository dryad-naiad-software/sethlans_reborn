# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A forwarded client address counts only behind Caddy's per-start secret (issues #420, #561).

The rules live in ``shared.proxy_trust.client_address``, which the manager's ``client_ip``, the setup views
and the worker page all use; they are tested here once."""

from __future__ import annotations

import pytest
from django.test import RequestFactory

from shared import proxy_trust
from workers.views._helpers import client_ip

SECRET = "s3cret-for-this-start"


def _meta(forwarded=None, secret=None, remote="127.0.0.1"):
    extra = {"REMOTE_ADDR": remote}
    if forwarded is not None:
        extra["HTTP_X_FORWARDED_FOR"] = forwarded
    if secret is not None:
        extra[proxy_trust.SECRET_META_KEY] = secret
    return extra


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv(proxy_trust.SECRET_ENV, SECRET)


def test_a_direct_caller_cannot_choose_its_address(configured):
    """#420: a local program sending its own X-Forwarded-For is known by its real address."""
    assert proxy_trust.client_address(_meta(forwarded="203.0.113.7")) == "127.0.0.1"


def test_a_wrong_secret_is_not_trusted(configured):
    """#420: a guessed secret does not unlock the forwarded address."""
    assert proxy_trust.client_address(_meta(forwarded="203.0.113.7", secret="wrong")) == "127.0.0.1"


def test_the_right_secret_uses_the_forwarded_address(configured):
    """#420: Caddy's request (secret set) is known by the address Caddy saw."""
    assert proxy_trust.client_address(_meta(forwarded="203.0.113.7", secret=SECRET)) == "203.0.113.7"


def test_the_last_forwarded_entry_is_the_one_caddy_saw(configured):
    """#420: an earlier entry is whatever a client sent; the last is the peer address."""
    assert proxy_trust.client_address(_meta(forwarded="1.2.3.4, 203.0.113.7", secret=SECRET)) == "203.0.113.7"


def test_no_secret_configured_never_trusts_the_header(monkeypatch):
    """#420: run from source or in tests, no forwarded header is believed, even an empty secret."""
    monkeypatch.delenv(proxy_trust.SECRET_ENV, raising=False)
    assert proxy_trust.client_address(_meta(forwarded="203.0.113.7", secret="")) == "127.0.0.1"
    assert proxy_trust.client_address(_meta(forwarded="203.0.113.7", secret="anything")) == "127.0.0.1"


def test_the_secret_without_a_forwarded_header_falls_back(configured):
    """#420: a trusted request that carries no X-Forwarded-For uses REMOTE_ADDR."""
    assert proxy_trust.client_address(_meta(secret=SECRET)) == "127.0.0.1"


def test_the_manager_client_ip_is_the_shared_helper(configured):
    """#561: ``client_ip`` has no rules of its own."""
    request = RequestFactory().get("/", **_meta(forwarded="203.0.113.7", secret=SECRET))
    assert client_ip(request) == "203.0.113.7"


def test_ensure_secret_makes_one_and_keeps_it():
    """#420: one random secret per start; asking again returns the same."""
    environ = {}
    first = proxy_trust.ensure_secret(environ)
    assert len(first) >= 32 and proxy_trust.ensure_secret(environ) == first
