# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A loopback HTTPS "manager" for the Blender add-on's pinned client (BA-NET-3, -4, -8).

``serving(folder, routes)`` serves on ``127.0.0.1`` (an ephemeral port) with the
self-signed certificate and server class of ``tests/unit/worker/_tls_loopback.py``.
``routes`` maps a path to an ``Answer``; any other path is a 404.  It yields an
``AddonServer``: the manager address, the certificate's fingerprint, the requests
that reached it and, for each accepted connection, its first byte (``b''`` when
the client sent nothing).  An ``Answer`` with ``hold`` sets ``arrived`` once its
request is read and answers only after ``release`` is set (or on exit).

On exit the server is shut down and closed; ``server_close`` joins every handler
thread (``block_on_close``), so the records are complete once the ``with`` block
has ended.

``silent_tcp()`` is a plain TCP server that never speaks TLS: it accepts one
connection, sets ``hello`` when the client's first bytes arrive and then says
nothing until exit, so the client hangs in its TLS handshake.

Module name starts with an underscore so pytest does not collect it.
"""
import contextlib
import dataclasses
import http.server
import json
import socket
import ssl
import threading

from tests.unit.worker._tls_loopback import TIMEOUT, _self_signed, _Server


@dataclasses.dataclass(frozen=True)
class Answer:
    status: int
    body: bytes = b''
    headers: tuple = ()
    content_length: bool = True  # False: no Content-Length, the body ends when the server closes
    hold: bool = False  # True: answer only once the test sets ``release``


def json_answer(status, data, headers=(), content_length=True, hold=False):
    """An ``application/json`` answer holding ``data``."""
    body = data if isinstance(data, bytes) else json.dumps(data).encode('utf-8')
    return Answer(status, body, (('Content-Type', 'application/json'),) + tuple(headers), content_length, hold)


@dataclasses.dataclass(frozen=True)
class Request:
    method: str
    path: str
    headers: dict  # lower-case names
    body: bytes


@dataclasses.dataclass
class AddonServer:
    url: str
    fingerprint: str
    requests: list
    first_bytes: list  # one entry per accepted connection
    arrived: threading.Event  # a held request has been read
    release: threading.Event  # set by the test: held answers go out


class _Handler(http.server.BaseHTTPRequestHandler):
    timeout = TIMEOUT

    def handle(self):
        """Note whether any byte arrives before reading a request."""
        try:
            first = self.rfile.peek(1)[:1]
        except OSError:
            first = b''
        self.server.first_bytes.append(first)
        if first:
            super().handle()

    def _answer(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else b''
        headers = {name.lower(): value for name, value in self.headers.items()}
        self.server.requests.append(Request(self.command, self.path, headers, body))
        answer = self.server.routes.get(self.path, Answer(404))
        if answer.hold:
            self.server.arrived.set()
            self.server.release.wait(TIMEOUT)
        self.send_response(answer.status)
        for name, value in answer.headers:
            self.send_header(name, value)
        if answer.content_length:
            self.send_header('Content-Length', str(len(answer.body)))
        self.end_headers()
        self.wfile.write(answer.body)

    do_GET = _answer  # noqa: N815 - http.server API
    do_POST = _answer  # noqa: N815 - http.server API

    def log_message(self, *args):
        pass


@contextlib.contextmanager
def serving(folder, routes):
    """A running server; shut down, closed and its threads joined on exit."""
    cert_path, key_path, fingerprint = _self_signed(folder)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    server = _Server(('127.0.0.1', 0), _Handler)
    server.requests, server.first_bytes, server.routes = [], [], dict(routes)
    server.arrived, server.release = threading.Event(), threading.Event()
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    thread.start()
    try:
        yield AddonServer(f'https://127.0.0.1:{server.server_address[1]}', fingerprint,
                          server.requests, server.first_bytes, server.arrived, server.release)
    finally:
        server.release.set()
        server.shutdown()
        server.server_close()
        thread.join(TIMEOUT)


@dataclasses.dataclass
class SilentServer:
    host: str
    port: int
    hello: threading.Event  # the client's first bytes (its TLS hello) arrived


@contextlib.contextmanager
def silent_tcp():
    """A loopback TCP server that reads one client's first bytes and never answers; joined on exit."""
    listener = socket.create_server(('127.0.0.1', 0))
    listener.settimeout(TIMEOUT)
    hello, release = threading.Event(), threading.Event()

    def run():
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(TIMEOUT)
            try:
                if conn.recv(1):
                    hello.set()
            except OSError:
                return
            release.wait(TIMEOUT)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield SilentServer('127.0.0.1', listener.getsockname()[1], hello)
    finally:
        release.set()
        thread.join(TIMEOUT)
        listener.close()
