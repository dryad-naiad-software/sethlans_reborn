# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FFmpeg download: redirects and the byte cap (#590)."""
import pytest
import requests

from tests._fake_http import FakeAdapter, redirect, response
from workers.services.parts_check.ffmpeg_download_pkg import download as download_mod

A, B = "https://a.invalid/ffmpeg.zip", "https://b.invalid/ffmpeg.zip"


def _serve(mocker, routes):
    adapter = FakeAdapter(routes)
    mocker.patch.object(requests.adapters.HTTPAdapter, "send", side_effect=adapter.send)
    return adapter


def test_a_redirect_is_followed_and_its_body_not_read(mocker, tmp_path):
    """#590: the archive behind a redirect is saved; the 3xx body stays unread."""
    adapter = _serve(mocker, {A: lambda u: redirect(u, B), B: lambda u: response(u, body=b"archive")})
    download_mod.stream_download(A, tmp_path / "f")
    assert (tmp_path / "f").read_bytes() == b"archive"
    assert adapter.answers[0].raw.reads == 0


def test_a_content_length_that_is_not_a_number_is_ignored(mocker, tmp_path):
    """#590: superscript digits in Content-Length do not crash the cap check."""
    _serve(mocker, {A: lambda u: response(u, headers={"Content-Length": "\u00b9\u00b2\u00b3"}, body=b"archive")})
    download_mod.stream_download(A, tmp_path / "f")
    assert (tmp_path / "f").read_bytes() == b"archive"


@pytest.mark.parametrize("headers", [{"Content-Length": "9"}, {}], ids=["declared", "undeclared"])
def test_a_download_over_the_cap_is_refused_and_removed(mocker, tmp_path, headers):
    """#590: more than MAX_BYTES fails for good and leaves no partial file."""
    mocker.patch.object(download_mod, "MAX_BYTES", 8)
    mocker.patch.object(download_mod, "CHUNK_SIZE", 4)
    _serve(mocker, {A: lambda u: response(u, headers=headers, body=b"x" * 9)})
    with pytest.raises(download_mod.DownloadFailedError) as info:
        download_mod.stream_download(A, tmp_path / "f")
    assert info.value.retryable is False
    assert not (tmp_path / "f").exists()
