# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ordered stop of a real Waitress server (``waitress_connections``, #887)."""

import threading
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest
import waitress
from waitress import wasyncore

from sethlans_manager import waitress_connections, waitress_launcher
from sethlans_manager.waitress_body_limits import limit_request_bodies

LIMIT_S = 10.0
LARGE = 30 * 1024 * 1024  # above the 16 MB Waitress keeps before a request thread has to wake its loop


@pytest.fixture
def server(monkeypatch):
    """A real server on a free loopback port, known to ``waitress_launcher``; ``/slow`` and
    ``/large`` (a 30 MB answer) wait for ``release``."""
    entered, release = threading.Event(), threading.Event()

    def app(environ, start_response):
        path = environ['PATH_INFO']
        if path != '/':
            entered.set()
            release.wait(LIMIT_S)
        answer = b'x' * LARGE if path == '/large' else b'done'
        start_response('200 OK', [('Content-Length', str(len(answer)))])
        return [answer[i:i + 65536] for i in range(0, len(answer), 65536)]

    server = waitress.create_server(app, host='127.0.0.1', port=0)
    limit_request_bodies(server, allow_uploads=True)  # the public listener's own close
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


def test_every_socket_closes_on_the_loops_thread_and_the_trigger_last(server, monkeypatch):
    """#887: a socket closed by another thread can crash the loop that waits on it."""
    loop = waitress_launcher._threads[0]
    closed = []
    close_socket, close_trigger = wasyncore.dispatcher.close, server.trigger.close

    def note(what, close):
        closed.append((what, threading.current_thread()))
        close()
    monkeypatch.setattr(wasyncore.dispatcher, 'close', lambda self: note(type(self).__name__, lambda: close_socket(self)))
    monkeypatch.setattr(server.trigger, 'close', lambda: note('trigger', close_trigger))
    idle = HTTPConnection('127.0.0.1', server.effective_port, timeout=LIMIT_S)
    try:
        idle.request('GET', '/')
        assert idle.getresponse().read() == b'done'

        waitress_launcher.stop_waitress_listeners()

        assert not loop.is_alive()
        names = [what for what, _ in closed]
        assert {thread for _, thread in closed} == {loop}
        assert names[0] == 'TcpWSGIServer' and names.index('trigger') > names.index('PathLimitedChannel')
    finally:
        idle.close()


def test_a_large_answer_still_running_arrives_whole(server):
    """#887: the trigger that sends a large answer on stays open until the answer is out."""
    busy = HTTPConnection('127.0.0.1', server.effective_port, timeout=LIMIT_S)
    stopper = threading.Thread(target=waitress_launcher.stop_waitress_listeners, args=(60.0,))
    try:
        busy.request('GET', '/large')
        assert server.entered.wait(LIMIT_S)
        stopper.start()
        while server.socket is not None:  # the listener is closed: the stop is under way
            stopper.join(0.01)
            assert stopper.is_alive()

        server.release.set()

        assert len(busy.getresponse().read()) == LARGE
        stopper.join(LIMIT_S)
        assert not stopper.is_alive()
    finally:
        busy.close()


@pytest.mark.parametrize('name', ['queue', 'lock', 'active_count'])
def test_a_waitress_without_what_the_stop_uses_is_refused_at_start(name):
    """#887: found out at the start, not at the stop."""
    server = waitress.create_server(lambda environ, start: [], host='127.0.0.1', port=0)
    real = server.task_dispatcher
    known = {key: getattr(real, key) for key in ('queue', 'lock', 'active_count') if key != name}
    server.task_dispatcher = SimpleNamespace(**known)
    try:
        with pytest.raises(RuntimeError):
            waitress_connections.check_internals(server)
    finally:
        server.task_dispatcher = real
        real.shutdown()
        server.close()
