# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"Shut down" in the web app keeps Sethlans off (#887): the launcher loop from source with its real
manager and Caddy. No worker: a real one would fetch Blender and measure this computer.
"""
import json
from http.cookiejar import CookieJar
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener

import pytest

from tests.integration.manager.setup_mode.setup_process import ADMIN_PASSWORD, Client, manager_answers

from ._loop_harness import unverified_context

pytestmark = pytest.mark.timeout(600, method="thread")


class _Browser:
    """An admin signed in to the web app through the launcher's Caddy."""

    def __init__(self, port):
        self.origin = f"https://127.0.0.1:{port}"
        self.cookies = CookieJar()
        self.opener = build_opener(HTTPSHandler(context=unverified_context()), HTTPCookieProcessor(self.cookies))
        self.opener.open(f"{self.origin}/api/auth/csrf/", timeout=60).close()

    def post(self, path, body):
        token = next(cookie.value for cookie in self.cookies if cookie.name == "csrftoken")
        headers = {"Content-Type": "application/json", "X-CSRFToken": token, "Origin": self.origin,
                   "Referer": self.origin + "/"}
        request = Request(self.origin + path, json.dumps(body).encode(), headers, method="POST")
        with self.opener.open(request, timeout=60) as answer:
            return json.loads(answer.read())


def test_shut_down_in_the_web_app_quits_everything_and_nothing_starts_again(loop_run, data_root):
    """#887: the answer arrives, the manager stops by itself with the code for "a person shut Sethlans
    down", and the launcher ends without a restart."""
    loop_run.start()
    loop_run.wait_state("SETUP", 60)
    client = Client(loop_run.public_port, ssl_context=unverified_context())
    assert client.auth(loop_run.token_bytes().decode("ascii")).status == 200
    assert client.submit(manager_answers(data_root, loop_run.public_port)).status == 200
    loop_run.wait_state("RUNNING")
    manager = loop_run.ctx.manager

    browser = _Browser(loop_run.public_port)
    browser.post("/api/auth/login/", {"username": "farmadmin", "password": ADMIN_PASSWORD})

    assert browser.post("/api/system/shutdown/", {}) == {"status": "shutting_down"}
    loop_run.wait_ended()
    assert manager.returncode == 14
    assert loop_run.state()["state"] == "STOPPING" and loop_run.ctx.states.last_reason is None
    assert loop_run.stop() == 0
