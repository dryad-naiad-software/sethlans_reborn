# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene download's failures (Blender scenes SC-WK-3 step 3, SC-WK-5; test 15).

The copy thread's session is a fake (no network): it records the request, serves the given body and
can block mid-body. After every failure no ``.part`` is left, the reservation is released and the
session is closed.
"""
import itertools
import threading

import pytest
import requests

from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.errors import AbortedError
from sethlans_worker_agent.scene_cache import fetch
from sethlans_worker_agent.scene_cache.acquire import acquire
from sethlans_worker_agent.scene_cache.errors import SceneError
from tests._fake_http import redirect

from ._world import BLEND, asset, make_scene_cache


class _Response:
    def __init__(self, status, body, block=None, on_block=None):
        self.status_code, self._body, self._block, self._on_block = status, body, block, on_block
        self.headers = {}

    def iter_content(self, size):
        yield self._body[:1024]
        if self._block is not None:
            if self._on_block is not None:
                self._on_block()
            self._block.wait(5)
        yield self._body[1024:]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Session(requests.Session):
    """A real session whose transport records the request and returns ``response``."""

    def __init__(self, response):
        super().__init__()
        self.trust_env = False
        self.response, self.requests, self.closed = response, [], threading.Event()

    def get_adapter(self, url):
        return self

    def send(self, request, **kwargs):
        self.requests.append((request.url, kwargs))
        return self.response

    def close(self):
        self.closed.set()


def _run(tmp_path, response, *, abort=Abort(), clock=None):
    sc, session = make_scene_cache(tmp_path), _Session(response)

    def factory(scene_cache, payload):
        kwargs = {'clock': clock} if clock is not None else {}
        return fetch.make_fetch(scene_cache, payload, session_factory=lambda: session, poll_seconds=0.005, **kwargs)
    with pytest.raises((SceneError, AbortedError)) as caught:
        with acquire(asset(BLEND, 'blend'), 1, abort, scene_cache=sc, fetch_factory=factory):
            pass
    return sc, session, caught.value


def _settled(sc, session, gate=None):
    if gate is not None:
        gate.set()
    for thread in [t for t in threading.enumerate() if t.name.startswith('stream-')]:
        thread.join(5)
    assert session.closed.is_set()
    assert list(sc.archive.layout.downloads.iterdir()) == []  # no .part left
    assert sc.archive.ledger.in_flight_reserved == 0


@pytest.mark.parametrize('status, body, message', [
    (404, b'', "Scene download failed: HTTP 404"),
    (302, b'', "Scene download failed: HTTP 302"),
    (200, BLEND + b'extra', "Scene download failed: scene is larger than the manager said"),
    (200, BLEND[:-10], "Scene download failed: scene download cut short"),
    (200, b'Y' * len(BLEND), "Scene check failed: its SHA-256 differs from the manager's"),
], ids=['404', '302', 'too-many', 'too-few', 'hash'])
def test_failures_give_their_message_and_leave_nothing(tmp_path, status, body, message):
    sc, session, error = _run(tmp_path, _Response(status, body))

    assert str(error) == message
    url, kwargs = session.requests[0]
    assert url.endswith('/api/assets/7/scene/')
    assert kwargs['stream'] is True and kwargs['timeout'] == (fetch.CONNECT_TIMEOUT, 5.0)
    _settled(sc, session)


def test_a_redirect_is_refused_with_its_body_unread(tmp_path):
    """#590: no redirect is followed and the 3xx body is never read."""
    response = redirect('https://manager.invalid/scene', 'https://elsewhere.invalid/x')
    sc, session, error = _run(tmp_path, response)

    assert str(error) == "Scene download failed: HTTP 302"
    assert response.raw.reads == 0 and len(session.requests) == 1
    _settled(sc, session)


def test_a_stall_names_the_manager(tmp_path):
    gate = threading.Event()
    ticks = itertools.count(0, 10)  # every clock read is 10 s later: past the 5 s stall at once
    sc, session, error = _run(tmp_path, _Response(200, BLEND, block=gate), clock=lambda: next(ticks))

    assert str(error) == "Scene download failed: The scene download from the manager stalled for 5 s"
    assert 'share' not in str(error)
    _settled(sc, session, gate)


def test_an_abort_takes_the_stop_path(tmp_path):
    gate, stop = threading.Event(), threading.Event()
    sc, session, error = _run(tmp_path, _Response(200, BLEND, block=gate, on_block=stop.set),
                              abort=Abort(shutdown=stop))

    assert isinstance(error, AbortedError) and error.cause == 'shutdown'
    _settled(sc, session, gate)
