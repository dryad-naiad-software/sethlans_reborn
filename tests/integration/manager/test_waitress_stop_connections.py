# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A stopping Waitress server does not wait for connections Caddy keeps open (#887)."""

import threading
from http.client import HTTPConnection

import pytest
import waitress

from sethlans_manager import waitress_launcher

LIMIT_S = 10.0


@pytest.fixture
def server(monkeypatch):
    """A real server on a free loopback port, known to ``waitress_launcher``; ``/slow`` waits for ``release``."""
    entered, release = threading.Event(), threading.Event()

    def app(environ, start_response):
        if environ['PATH_INFO'] == '/slow':
            entered.set()
            release.wait(LIMIT_S)
        start_response('200 OK', [('Content-Length', '4')])
        return [b'done']

    server = waitress.create_server(app, host='127.0.0.1', port=0)
    server.entered, server.release = entered, release
    thread = threading.Thread(target=server.run, daemon=True)
    monkeypatch.setattr(waitress_launcher, '_servers', [server])
    monkeypatch.setattr(waitress_launcher, '_threads', [thread])
    thread.start()
    yield server
    release.set()
    waitress_launcher.stop_waitress_listeners()
    thread.join(LIMIT_S)
    assert not thread.is_alive()


def test_an_idle_connection_is_closed_and_a_running_request_still_answered(server):
    """#887: the stop ends once the running request is answered, with an idle connection still open."""
    idle = HTTPConnection('127.0.0.1', server.effective_port, timeout=LIMIT_S)
    busy = HTTPConnection('127.0.0.1', server.effective_port, timeout=LIMIT_S)
    try:
        idle.request('GET', '/')
        assert idle.getresponse().read() == b'done'
        busy.request('GET', '/slow')
        assert server.entered.wait(LIMIT_S)
        stopper = threading.Thread(target=waitress_launcher.stop_waitress_listeners, args=(60.0,))
        stopper.start()
        assert idle.sock.recv(1) == b''  # closed while the other request still runs
        assert stopper.is_alive()

        server.release.set()

        assert busy.getresponse().read() == b'done'
        stopper.join(LIMIT_S)  # far below the 60 s it may take
        assert not stopper.is_alive()
    finally:
        idle.close()
        busy.close()
