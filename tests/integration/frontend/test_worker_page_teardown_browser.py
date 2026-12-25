# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The end of a worker page browser test: the page goes before its server (``_worker_cards_browser``).
"""

import contextlib
import functools
import threading
import time

import pytest
from playwright.sync_api import Error

from sethlans_worker_agent.web_ui import server

from . import _worker_cards_browser as ui

WAIT_S = 20


@pytest.fixture
def two_pages(browser):
    """The page under test and the page of "the next test", each in its own context.

    Not pytest-playwright's ``page``: should this test fail, the page's handlers and any error
    Playwright still keeps are cleared here, so the tests after it run on a clean browser.
    """
    contexts = [browser.new_context(), browser.new_context()]
    pages = [context.new_page() for context in contexts]
    yield pages
    for clear in (lambda: pages[0].unroute_all(behavior='ignoreErrors'), pages[1].title):
        with contextlib.suppress(Error):
            clear()
    for context in contexts:
        context.close()


@pytest.fixture
def release(mocker):
    """The event that lets the held status answers go, and the server threads holding one.

    Set and waited for at the end whatever happens, before ``mocker`` puts the real functions back.
    """
    event, threads = threading.Event(), []
    yield event, threads
    event.set()
    for thread in threads:
        thread.join(WAIT_S)


def test_a_status_request_held_over_the_teardown_leaves_no_error(two_pages, release, monkeypatch, mocker, tmp_path):
    """#714: a status request still open when the server stops raises nothing in the calls after it."""
    page, next_page = two_pages
    go, threads = release
    held = threading.Event()

    def hold():
        threads.append(threading.current_thread())
        held.set()
        go.wait(WAIT_S)
        return 8

    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as (base_url, _data_dir):
        mocker.patch('sethlans_worker_agent.web_ui.status.get_cpu_thread_count', side_effect=hold)
        page.route('**/api/status', lambda route: route.fulfill(response=route.fetch()))
        page.goto(f'{base_url}/')
        deadline = time.monotonic() + WAIT_S
        while not held.is_set():
            assert time.monotonic() < deadline, 'the status request never reached the server'
            page.title()  # lets Playwright run the route handler
        # The server cuts the held request off at once, not after the 5 s Waitress gives it.
        dispatcher = server._server.task_dispatcher
        monkeypatch.setattr(dispatcher, 'shutdown', functools.partial(dispatcher.shutdown, timeout=0))

    # Playwright raises a handler's error at the first call after it arrived; three calls, because it can
    # arrive a moment later.
    assert [next_page.title() for _ in range(3)] == [''] * 3
    assert page.is_closed()
