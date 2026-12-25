# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The request to the worker page (#708), over a real loopback HTTPS server: only the wire shows that the
self-signed certificate is accepted, no proxy is used, a redirect is refused and a big answer is not read."""

from __future__ import annotations

import http.server
import json
import ssl
import threading

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")

from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

from shared import loopback_https  # noqa: E402
from shared.tray import worker_state as ws  # noqa: E402
from shared.tray.worker_poller import MAX_STATUS_BYTES, WorkerPoller  # noqa: E402
from tests.unit.shared._cert_utils_helpers import _quick_cert, _write_pem  # noqa: E402

GOOD = b'{"worker": {"paused": false, "manager_state": "accepted"}, "active_jobs": []}'


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server's name
        self.server.asked.append(self.path)
        code, body = self.server.answer
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # the client leaves without reading all of the big answer


@pytest.fixture(scope="module")
def tls_context(tmp_path_factory):
    folder = tmp_path_factory.mktemp("worker-page")
    key = ec.generate_private_key(ec.SECP256R1())
    _write_pem(_quick_cert(key), key, folder / "cert.pem", folder / "key.pem")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return context


@pytest.fixture
def serve(tls_context):
    """Start a worker page's stand-in on a free port."""
    running = []

    def start():
        server = _Server(("127.0.0.1", 0), _Handler)
        server.socket = tls_context.wrap_socket(server.socket, server_side=True)
        server.asked, server.answer = [], (200, GOOD)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        running.append((server, thread))
        return server

    yield start
    for server, thread in running:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def use_port(monkeypatch, isolated_worker_identity):
    """Set the worker page's port in the worker's config file, as a person would."""
    for name in ("SETHLANS_WORKER_UI_PORT", "SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT"):
        monkeypatch.delenv(name, raising=False)
    isolated_worker_identity.mkdir()

    def use(server):
        (isolated_worker_identity / "config.json").write_text(
            json.dumps({"worker": {"ui_port": server.server_address[1]}}))
    return use


def test_the_status_is_asked_on_the_port_the_worker_uses_now(serve, use_port, monkeypatch):
    """#708: self-signed certificate, no proxy, and the port read again for each request."""
    for name in ("HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    poller, before, after = WorkerPoller(), serve(), serve()
    for server in (before, after):
        use_port(server)
        assert poller._fetch() == json.loads(GOOD)
    assert before.asked == after.asked == ["/api/status"]


@pytest.mark.parametrize(("code", "body"), [
    (302, b""),
    (200, GOOD + b" " * MAX_STATUS_BYTES),  # good JSON, only too long
    (200, b"<html>"),
    (200, b"[" * 100_000),
], ids=["redirect", "too long", "not JSON", "nested too deep"])
def test_an_answer_that_is_not_the_workers_is_refused(serve, use_port, code, body):
    """#708: a redirect is not followed, and at most 1 MiB is read."""
    server = serve()
    server.answer = (code, body)
    use_port(server)
    with pytest.raises(ws.WrongAnswer):
        WorkerPoller()._fetch()
    assert server.asked == ["/api/status"]


def test_an_http_error_is_a_failed_ask(serve, use_port):
    """#708: Caddy answers 502 while the worker behind it starts or stops; that alone is not "Not answering"."""
    server = serve()
    server.answer = (502, b"")
    use_port(server)
    with pytest.raises(OSError):
        WorkerPoller()._fetch()


def test_another_computer_is_never_asked():
    """#708: the certificate is not checked, so only this computer may be asked."""
    with pytest.raises(ValueError, match="loopback"):
        loopback_https.open_loopback("https://192.0.2.1:8081/api/status", 0.01)
