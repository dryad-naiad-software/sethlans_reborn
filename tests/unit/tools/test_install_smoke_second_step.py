# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What ``tools/_install_smoke_second_step.py`` accepts, and how the smoke's admin session sends a body."""
import io

import pytest

import _install_smoke_ffmpeg
import _install_smoke_second_step as smoke

PICTURE = ["10" * 10 + "1"] * 21


class Manager:
    """Answers like the manager; ``on`` is what it says after the start."""

    def __init__(self, picture, on=False):
        self.picture, self.on, self.calls = picture, on, []

    def call(self, path, body=None):
        self.calls.append((path, body))
        return {"on": self.on} if body is None else {"qr": self.picture, "key": "GEZD"}


def test_a_picture_passes_and_the_set_up_is_never_confirmed():
    """Requirement: the check leaves the account as it is."""
    manager = Manager(PICTURE)
    smoke.check_second_step(manager, "secret-word")
    assert manager.calls == [("/api/auth/second-step/start/", {"password": "secret-word"}), ("/api/auth/second-step/", None)]


@pytest.mark.parametrize("picture, on, problem", [
    (None, False, "no picture"), ([], False, "0 rows"), (PICTURE[:20], False, "20 rows"),
    (PICTURE + ["1"], False, "not square"), (["2" * 21] * 21, False, "else than 0 and 1"),
    (PICTURE, True, "not off"),
], ids=["missing", "empty", "small", "uneven", "other signs", "turned on"])
def test_anything_else_fails(picture, on, problem):
    """Requirement: a bundle without the picture library must not pass."""
    with pytest.raises(smoke.SecondStepCheckFailed, match=problem):
        smoke.check_second_step(Manager(picture, on), "secret-word")


def test_the_admin_session_sends_the_newest_csrf_token_with_every_body(mocker):
    """The token changes at sign-in; a request with a body also names the page it comes from, one without does not."""
    sent = []

    class Cookie:
        name = "csrftoken"
        value = "first"

    class Opener:
        def open(self, request, timeout):
            sent.append((request.selector, request.get_method(), dict(request.header_items())))
            if request.selector.endswith("/login/"):
                Cookie.value = "second"
            return io.BytesIO(b"{}")

    mocker.patch.object(_install_smoke_ffmpeg.http.cookiejar, "CookieJar", return_value=[Cookie])
    mocker.patch.object(_install_smoke_ffmpeg.urllib.request, "build_opener", return_value=Opener())

    session = _install_smoke_ffmpeg.AdminSession("https://127.0.0.1:1", "boss", "pw")
    session.call("/api/auth/second-step/start/", {"password": "pw"})
    session.call("/api/auth/second-step/")

    tokens = [(path, method, headers.get("X-csrftoken"), headers.get("Referer")) for path, method, headers in sent]
    assert tokens == [
        ("/api/auth/csrf/", "GET", None, None),
        ("/api/auth/login/", "POST", "first", "https://127.0.0.1:1/"),
        ("/api/auth/second-step/start/", "POST", "second", "https://127.0.0.1:1/"),
        ("/api/auth/second-step/", "GET", None, None),
    ]
