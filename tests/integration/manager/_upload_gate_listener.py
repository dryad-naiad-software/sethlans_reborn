# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A running Waitress listener with the upload gate, and a credential lookup the test holds (issue #592)."""

import socket
import threading
import time

import waitress
from waitress import wasyncore

from sethlans_manager.waitress_body_limits import limit_request_bodies

from .test_waitress_body_limits import CEILING, LARGE, _read_all, _statuses

OUTPUT = '/api/jobs/7/upload_output/'
SECONDS = 10  # the most any wait here may take


class HeldLookup:
    """Stands in for ``Token``: ``objects.filter(...).exists()`` waits for ``go``."""

    def __init__(self):
        self.objects = self
        self.started, self.go = threading.Semaphore(0), threading.Event()
        self.found = True

    def filter(self, **_conditions):
        return self

    def exists(self):
        self.started.release()
        assert self.go.wait(SECONDS)
        return self.found

    def wait_started(self):
        assert self.started.acquire(timeout=SECONDS)


class Listener:
    """A running listener; its app answers each request with the request's path."""

    def __init__(self):
        self.calls, self.hold = [], {}
        self.stopped = False
        self.server = waitress.create_server(
            self._app, host='127.0.0.1', port=0, threads=2, max_request_body_size=CEILING, ident='gate-test')
        limit_request_bodies(self.server, allow_uploads=True)
        self.server.upload_gate.seconds = 60  # a stalled machine is not a hung lookup
        self.port = self.server.effective_port
        self.thread = threading.Thread(target=self._run, name='gate-test-waitress', daemon=True)
        self.thread.start()

    def _app(self, environ, start_response):
        path = environ['PATH_INFO']
        self.calls.append((path, environ['wsgi.input'].read()))
        if path in self.hold:
            assert self.hold[path].wait(SECONDS)
        start_response('200 OK', [('Content-Length', str(len(path)))])
        return [path.encode()]

    def on_loop(self, call):
        """Run *call* on the network thread and return what it returns."""
        done, result = threading.Event(), []
        self.server.trigger.pull_trigger(lambda: (result.append(call()), done.set()))
        assert done.wait(SECONDS)
        return result[0]

    def channels(self):
        return list(self.server.active_channels.values())

    def connect(self):
        return socket.create_connection(('127.0.0.1', self.port), timeout=SECONDS)

    def small_request(self):
        """A request on a connection of its own, start to finish."""
        with self.connect() as sock:
            sock.sendall(get('/small', close=True))
            return _statuses(_read_all(sock))

    def wait_until(self, condition):
        """Let the network loop turn until *condition* holds."""
        deadline = time.monotonic() + SECONDS
        while not condition():
            assert time.monotonic() < deadline
            self.on_loop(lambda: None)

    def wait_no_connections(self):
        self.wait_until(lambda: not self.server.active_channels)

    def _run(self):
        try:
            self.server.run()
        except OSError:
            # ``close`` from another thread can take a socket from under the loop's
            # ``select``; the manager's listener thread catches that too.
            assert self.stopped

    def stop(self):
        """Stop as the manager does: ``close`` from another thread; the loop
        then ends by itself once its connections are closed."""
        if self.stopped:
            return
        self.stopped = True
        self.server.close()
        self.thread.join(SECONDS)
        assert not self.thread.is_alive()
        wasyncore.close_all(self.server._map, ignore_all=True)
        self.server.task_dispatcher.shutdown()


def get(path, close=False):
    return f"GET {path} HTTP/1.1\r\nHost: x\r\n{'Connection: close' if close else 'X-Keep: 1'}\r\n\r\n".encode()


def upload(extra='', length=LARGE, token='abc'):
    framing = 'Transfer-Encoding: chunked' if length is None else f'Content-Length: {length}'
    return (f'POST {OUTPUT} HTTP/1.1\r\nHost: x\r\nAuthorization: Token {token}\r\n{framing}\r\n{extra}\r\n').encode()
