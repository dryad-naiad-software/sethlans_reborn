# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The optional phone code at sign-in (#946) through the real front door: Caddy, HTTPS, the running manager.

No worker and no render. Each code works once and a code of the step before or after now counts too, so the
two codes the test needs are those of this 30-second step and the next one: nothing has to wait.
"""
import base64
import functools
import time

import pytest

from shared import public_host
from tests.e2e import caddy_process
from tests.e2e.accounts_client import WebClient
from tests.e2e.process_manager import (
    ADMIN_PASSWORD, ADMIN_USERNAME, build_manager_env, find_free_port, generate_secrets, kill_process_tree,
    setup_database, start_manager,
)
from workers.services.second_step import known_computers, totp

pytestmark = pytest.mark.timeout(600)

DAY_S = 24 * 60 * 60


@pytest.fixture
def new_browser(tmp_path, monkeypatch):
    """Makes browsers, each with its own cookies, for a fresh manager behind Caddy on 127.0.0.1 only."""
    monkeypatch.setattr(caddy_process, "render_manager_caddyfile", functools.partial(
        caddy_process.render_manager_caddyfile, public_bind=public_host.bind_line(["127.0.0.1"])))
    port = find_free_port()
    made = generate_secrets()
    env = build_manager_env(
        tmp_path / "e2e.sqlite3", tmp_path / "media", made["enrollment_key"], made["secret_key"], port)
    setup_database(env)
    manager = start_manager(env, port)
    browsers = []

    def make():
        browsers.append(WebClient(f"https://127.0.0.1:{port}", env))
        return browsers[-1]

    try:
        yield make
    finally:
        for browser in browsers:
            browser.session.close()
        kill_process_tree(manager)


def _sign_out(browser):
    assert browser.post("/api/auth/logout/").status_code == 200
    _assert_signed_out(browser)


def _assert_signed_out(browser):
    assert browser.get("/api/auth/user/").status_code in (401, 403)


def _assert_asked_for_the_code(browser):
    """The right password alone: refused with the question for the code, and nobody is signed in."""
    answer = browser.login(ADMIN_USERNAME, ADMIN_PASSWORD)
    assert (answer.status_code, answer.json()["code"]) == (403, "second_step_required"), answer.text
    _assert_signed_out(browser)


def _turn_on(browser, step):
    """Turn the phone code on with the code of ``step``; returns the secret, read from the key a person types."""
    started = browser.post("/api/auth/second-step/start/", {"password": ADMIN_PASSWORD})
    assert started.status_code == 200, started.text
    secret = base64.b32decode(started.json()["key"].replace(" ", ""))
    confirmed = browser.post("/api/auth/second-step/confirm/", {"code": totp.code_at(secret, step)})
    assert confirmed.status_code == 200, confirmed.text
    return secret


def _remembered_cookie(browser):
    """The one cookie of the remembered computer in the browser's jar."""
    found = [cookie for cookie in browser.session.cookies if cookie.name.startswith(known_computers.cookie_name(""))]
    assert len(found) == 1, [cookie.name for cookie in browser.session.cookies]
    return found[0]


def test_phone_code_then_a_remembered_computer_through_the_front_door(new_browser):
    """#946: with the phone code on, a sign-in needs both steps; a remembered browser is not asked again for
    30 days, by a Secure, HttpOnly cookie that comes back over HTTPS; another browser is still asked."""
    browser = new_browser()
    browser.sign_in(ADMIN_USERNAME, ADMIN_PASSWORD)
    step = totp.step_at(time.time())
    secret = _turn_on(browser, step)
    _sign_out(browser)

    _assert_asked_for_the_code(browser)
    finished = browser.post("/api/auth/login/second-step/", {"code": totp.code_at(secret, step + 1), "remember": True})
    assert finished.status_code == 200, finished.text
    assert browser.get("/api/auth/user/").json()["username"] == ADMIN_USERNAME

    cookie = _remembered_cookie(browser)
    assert cookie.secure
    assert cookie.has_nonstandard_attr("HttpOnly")
    assert 29 * DAY_S < cookie.expires - time.time() <= 30 * DAY_S
    _sign_out(browser)

    again = browser.login(ADMIN_USERNAME, ADMIN_PASSWORD)
    assert again.status_code == 200, again.text
    assert again.url.startswith("https://")
    assert f"{cookie.name}={cookie.value}" in again.request.headers["Cookie"]
    assert browser.get("/api/auth/user/").json()["username"] == ADMIN_USERNAME

    _assert_asked_for_the_code(new_browser())
