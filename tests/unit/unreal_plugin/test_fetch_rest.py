# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-PKG-2: the fetch tool's one HTTP function (token handling, retries, limits)."""
import http.client
import urllib.error

import pytest

from tools.unreal_plugin_fetch import rest


class _Resp:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n):
        return self.data[:n]


def test_token_is_an_unredirected_header(monkeypatch):
    """UP-PKG-2: the token never travels in a header a redirect would carry."""
    seen = []
    monkeypatch.setattr(rest.urllib.request, "urlopen", lambda req, timeout: seen.append((req, timeout)) or _Resp(b"{}"))
    assert rest.http_get("https://api.github.com/x", "secret", 10) == b"{}"
    req, timeout = seen[0]
    assert req.unredirected_hdrs["Authorization"] == "Bearer secret"
    assert "Authorization" not in req.headers
    assert req.get_header("Accept") == "application/vnd.github+json"
    assert req.get_header("X-github-api-version") == "2022-11-28"
    assert timeout == 60


@pytest.mark.parametrize("make_error, tries", [
    (lambda url: urllib.error.HTTPError(url, 503, "x", {}, None), 3),
    (lambda url: urllib.error.HTTPError(url, 404, "x", {}, None), 1),
    (lambda url: http.client.IncompleteRead(b"x"), 3),
], ids=["5xx", "4xx", "incomplete_read"])
def test_retries_on_network_error_or_5xx_but_not_4xx(monkeypatch, make_error, tries):
    """UP-PKG-2: at most 3 tries on a network error (an IncompleteRead too) or a 5xx answer; a 4xx fails at once."""
    monkeypatch.setattr(rest.time, "sleep", lambda s: None)
    calls = []

    def opener(req, timeout):
        calls.append(1)
        raise make_error(req.full_url)

    monkeypatch.setattr(rest.urllib.request, "urlopen", opener)
    with pytest.raises(rest.FetchError):
        rest.http_get("https://api.github.com/x", "t", 10)
    assert len(calls) == tries


def test_oversized_body_is_refused(monkeypatch):
    """UP-PKG-2: a body over the limit fails (the artifact is read with a limit)."""
    monkeypatch.setattr(rest.urllib.request, "urlopen", lambda req, timeout: _Resp(b"x" * 11))
    with pytest.raises(rest.FetchError):
        rest.http_get("https://api.github.com/x", "t", 10)
