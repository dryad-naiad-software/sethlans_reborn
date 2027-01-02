# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Check that a running, installed manager uses the FFmpeg that came with it (issue #835).

Asks ``GET /api/ffmpeg-status/`` as the admin: the manager started the
program that came with it by itself and downloaded nothing. Then every
video preset is encoded with that same file (``check_ffmpeg_encodes``).

Used by ``tools/install_smoke.py`` on the build and by
``tools/ci/install_check_ffmpeg.py`` on the installed product and in the
Docker image (#852).
"""

from __future__ import annotations

import http.cookiejar
import json
import pathlib
import tempfile
import time
import urllib.error
import urllib.request

from _smoke_common import _insecure_context, _NoRedirect
from check_ffmpeg_encodes import check_presets

READY_SECONDS = 150  # more than the manager's own tries on a slow first start (105 s)
HTTP_SECONDS = 30


class FFmpegCheckFailed(Exception):
    """The manager does not use the FFmpeg that came with it."""


class AdminSession:
    """The admin signed in as the web app does it. The cookies are kept: the shared
    ``http_call`` keeps only one ``Set-Cookie`` of an answer. Every request with a body
    carries the CSRF token, also after signing in, which gives a new one."""

    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=_insecure_context()),
            urllib.request.HTTPCookieProcessor(self.cookies), _NoRedirect())
        self.call("/api/auth/csrf/")
        self.call("/api/auth/login/", {"username": username, "password": password})

    def _csrf_headers(self) -> dict:
        token = next((cookie.value for cookie in self.cookies if cookie.name == "csrftoken"), "")
        return {"X-CSRFToken": token, "Origin": self.base_url, "Referer": self.base_url + "/"}

    def call(self, path: str, body: dict | None = None) -> object:
        """The JSON answer of one request (``None`` without one); any status but 2xx is a failure."""
        raw = self.page(path, body)
        try:
            return json.loads(raw) if raw else None
        except ValueError as exc:
            raise FFmpegCheckFailed(f"{path} did not answer JSON") from exc

    def page(self, path: str, body: dict | None = None) -> bytes:
        """The body of one answer as it came; any status but 2xx is a failure."""
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json", **({} if body is None else self._csrf_headers())}
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=HTTP_SECONDS) as answer:
                return answer.read()
        except urllib.error.HTTPError as exc:
            raise FFmpegCheckFailed(f"{path} answered {exc.code}") from exc
        except OSError as exc:
            raise FFmpegCheckFailed(f"{path} did not answer: {exc}") from exc


def ffmpeg_block(answer: object) -> dict:
    """The admin's ``ffmpeg`` block of the status answer, or an empty one."""
    block = answer.get("ffmpeg") if isinstance(answer, dict) else None
    return block if isinstance(block, dict) else {}


def status_problems(block: dict, program: pathlib.Path) -> list[str]:
    """The manager runs ``program``, the one that came with it."""
    problems = [f"{key} is {block.get(key)!r}, not {wanted!r} (error: {block.get('error')!r})"
                for key, wanted in (("status", "ready"), ("source", "installed")) if block.get(key) != wanted]
    if pathlib.Path(block.get("path") or "").resolve() != program.resolve():
        problems.append(f"path is {block.get('path')!r}, not {str(program)!r}")
    return problems


def download_problems(manager_data: pathlib.Path) -> list[str]:
    """The manager's data folder is there and holds no downloaded FFmpeg."""
    if not manager_data.is_dir():
        return [f"no manager data folder {manager_data}"]
    return [f"a downloaded FFmpeg file is there: {path}"
            for path in sorted((manager_data / "bin" / "ffmpeg").rglob("*")) if path.is_file()]


def check_running_manager(base_url: str, username: str, password: str, program: pathlib.Path,
                          manager_data: pathlib.Path) -> None:
    """Both checks; raises with every problem found."""
    session = AdminSession(base_url, username, password)
    deadline = time.monotonic() + READY_SECONDS
    block = ffmpeg_block(session.call("/api/ffmpeg-status/"))
    while block.get("status") == "installing" and time.monotonic() < deadline:
        time.sleep(1)
        block = ffmpeg_block(session.call("/api/ffmpeg-status/"))
    problems = status_problems(block, program) + download_problems(manager_data)
    if problems:
        raise FFmpegCheckFailed("; ".join(problems))
    print(f"OK       the manager uses the FFmpeg that came with it and downloaded none: {block['path']}")
    with tempfile.TemporaryDirectory() as scratch:
        check_presets(block["path"], pathlib.Path(scratch))
