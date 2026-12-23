# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.http_redirects``: redirects followed here, no 3xx body read (#590)."""
import pytest
import requests

from shared import http_redirects
from shared.blender_sources import sources
from shared.blender_sources.errors import SourceFailure
from tests._fake_http import FakeAdapter, redirect, response

A, B, C = "https://a.invalid/f", "https://a.invalid/g", "https://b.invalid/h"


def _open(adapter, url=A, **session_headers):
    session = adapter.session()
    session.headers.update(session_headers)
    with http_redirects.open_download(url, 5, session) as final:
        return final, final.content


def test_redirects_are_followed_to_the_final_file_without_reading_a_3xx():
    """#590: a compressed 3xx body is never read; the final file is returned."""
    adapter = FakeAdapter({A: lambda u: redirect(u, "/g"), B: lambda u: redirect(u, C, 307),
                           C: lambda u: response(u, body=b"file")})
    _, content = _open(adapter)
    assert content == b"file"
    assert [r.url for r in adapter.sent] == [A, B, C]
    assert [a.raw.reads for a in adapter.answers[:2]] == [0, 0]
    assert all(r.headers["Accept-Encoding"] == "identity" for r in adapter.sent)


def test_a_redirect_loop_stops_at_the_hop_limit():
    """#590: the hop limit refuses a loop."""
    adapter = FakeAdapter({A: lambda u: redirect(u, A)})
    with pytest.raises(requests.exceptions.TooManyRedirects):
        _open(adapter)
    assert len(adapter.sent) == http_redirects.MAX_REDIRECTS + 1
    assert not any(a.raw.reads for a in adapter.answers)


@pytest.mark.parametrize("answer, error", [
    (lambda u: response(u, headers={"Content-Encoding": "gzip"}, body=b"x"), requests.exceptions.ContentDecodingError),
    (lambda u: redirect(u, "http://a.invalid/g"), http_redirects.RedirectRefused),
    (lambda u: response(u, 302, body=b"x"), requests.exceptions.HTTPError),
    (lambda u: response(u, 404, body=b"x"), requests.exceptions.HTTPError),
], ids=["compressed", "leaves-https", "3xx-without-location", "404"])
def test_a_refused_answer_is_never_read(answer, error):
    """#590: compressed, downgrading, unfollowable and error answers raise with the body unread."""
    adapter = FakeAdapter({A: answer})
    with pytest.raises(error):
        _open(adapter)
    assert len(adapter.sent) == 1
    assert adapter.answers[0].raw.reads == 0


@pytest.mark.parametrize("port", ["abc", "99999"])
def test_a_bad_port_in_a_location_is_a_bad_redirect(port):
    """#590: a same-host Location with a bad port is refused, not a raw ValueError (mirrors still fail over)."""
    adapter = FakeAdapter({A: lambda u: redirect(u, f"https://a.invalid:{port}/g")})
    with pytest.raises(http_redirects.RedirectRefused):
        _open(adapter)
    with pytest.raises(SourceFailure, match="^bad redirect$"):
        sources.get_checked(adapter.session(), A, 5)


@pytest.mark.parametrize("target, kept", [(B, True), (C, False)], ids=["same-host", "other-host"])
def test_authorization_is_not_sent_to_another_host(target, kept):
    """#590: following redirects ourselves keeps the requests rule for Authorization."""
    adapter = FakeAdapter({A: lambda u: redirect(u, target), target: lambda u: response(u)})
    _open(adapter, Authorization="Token t")
    assert ("Authorization" in adapter.sent[1].headers) is kept
