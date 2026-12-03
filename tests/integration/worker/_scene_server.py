# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A real HTTPS "manager" on loopback that serves scene files (Blender scenes chunk 3, test 23).

``serving(folder, files)`` serves ``files`` ({url path: bytes}) with ``Content-Length`` on
``127.0.0.1`` (an ephemeral port), with the self-signed certificate of ``_tls_loopback``, and yields
the base URL, the certificate's fingerprint and the GET paths that reached it. Any other path is a 404.

Module name starts with an underscore so pytest does not collect it.
"""
import contextlib
import dataclasses
import http.server
import ssl
import threading

from tests.unit.worker._tls_loopback import _self_signed


@dataclasses.dataclass
class SceneServer:
    url: str
    fingerprint: str
    gets: list


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server API
        self.server.gets.append(self.path)
        body = self.server.files.get(self.path)
        if body is None:
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


@contextlib.contextmanager
def serving(folder, files):
    cert_path, key_path, fingerprint = _self_signed(folder)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    server = _Server(('127.0.0.1', 0), _Handler)
    server.gets, server.files = [], dict(files)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    thread.start()
    try:
        yield SceneServer(f'https://127.0.0.1:{server.server_address[1]}/', fingerprint, server.gets)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
