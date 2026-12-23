# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Another program on a port of the manager or the worker (#610), with real sockets and processes.

The listeners are on free ports the system chooses; time is a clock that goes on
at every reading, so the two seconds pass in a few checks.
"""
import json
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from launcher import loop_decisions as ld
from launcher import starting, supervision
from sethlans_worker_agent import config, start_failure
from sethlans_worker_agent.web_ui import port_check
from shared import port_wait, start_failure as shared_start_failure
from tests.unit.launcher._loop_fakes import make_ctx


def _clock():
    seconds = iter(range(1000))
    return lambda: float(next(seconds))


def _listener() -> socket.socket:
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as Waitress does
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    return sock


@pytest.fixture(autouse=True)
def _quit_state():
    supervision._reset_quit_requested_for_tests()
    yield
    supervision._reset_quit_requested_for_tests()


@pytest.fixture
def manager_ports(monkeypatch, mocker):
    """Two listeners standing in for the manager's ports; no manager or Caddy is really run."""
    public, internal = _listener(), _listener()
    monkeypatch.setenv("SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC", str(public.getsockname()[1]))
    monkeypatch.setenv("SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL", str(internal.getsockname()[1]))
    monkeypatch.delenv("SETHLANS_MANAGER_LOOPBACK_PORT", raising=False)
    mocker.patch.object(starting.caddy_wiring, "configured_public_port", return_value=8080)
    mocker.patch.object(starting.caddy_wiring, "stop_caddy")
    mocker.patch.object(starting.proxy_trust, "new_secret")
    mocker.patch.object(starting.supervision, "stop_broadcaster")
    mocker.patch.object(starting, "quit_aware_wait", return_value=False)  # the clock alone moves the time on
    spawn = mocker.patch.object(starting.components, "start_manager")
    yield {"public": public, "internal": internal, "spawn": spawn}
    public.close()
    internal.close()


@pytest.mark.parametrize("taken", ["public", "internal"])
def test_a_program_on_a_manager_port_means_no_manager(manager_ports, tmp_path, taken):
    """#610: the reason names the port and nothing is started."""
    manager_ports["internal" if taken == "public" else "public"].close()
    port = manager_ports[taken].getsockname()[1]

    decision = starting.start_mode(make_ctx(tmp_path, clock=_clock()), "manager")

    assert decision == ld.Decision(
        ld.FAILED, reason=f"The manager could not start: another program is using port {port} on this computer.")
    manager_ports["spawn"].assert_not_called()


def test_a_port_that_frees_in_time_lets_the_manager_start(manager_ports, mocker, tmp_path):
    """#610: an earlier manager that is just ending does not fail the start."""
    manager_ports["internal"].close()
    mocker.patch.object(starting, "quit_aware_wait", side_effect=lambda s: manager_ports["public"].close())

    assert starting._launch_manager(make_ctx(tmp_path, clock=_clock())) is None
    manager_ports["spawn"].assert_called_once()


def test_a_port_an_ended_server_just_served_is_free():
    """#610: connections the old manager closed (TIME_WAIT) do not fail its own restart."""
    server = _listener()
    port = server.getsockname()[1]
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        accepted, _ = server.accept()
        accepted.close()
        assert client.recv(1) == b""
    server.close()

    assert port_wait.is_free_on_loopback(port)


class _Health(BaseHTTPRequestHandler):
    """An earlier worker's page: it answers health as a worker does."""

    def do_GET(self):  # noqa: N802 - the stdlib's name
        body = json.dumps({"boot_id": "earlier", "version": "0"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


_DEAF = "import sys; sys.stdin.read()"
_BOUND = ("import socket, sys\ns = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\n"
          "sys.stdin.read()")


@pytest.mark.parametrize(("code", "started"), [(_DEAF, False), (_BOUND, True)], ids=["not-bound", "bound"])
def test_another_programs_health_answer_is_not_the_worker(mocker, tmp_path, code, started):
    """#610: a worker counts as started only once its own process tree listens."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Health)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE)
    mocker.patch.object(starting, "worker_health_port", return_value=1)
    mocker.patch.object(starting, "local_health_url", return_value=f"http://127.0.0.1:{server.server_port}/api/health/")
    mocker.patch.object(starting.components, "start_worker", return_value=child)
    mocker.patch.object(starting, "HEALTH_TIMEOUT", 1.0 if not started else 30.0)
    mocker.patch.object(starting, "end_process", return_value=None)
    try:
        reason = starting._start_worker(make_ctx(tmp_path))
    finally:
        child.stdin.close()
        child.wait(timeout=10)
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)

    assert (reason is None) is started


def test_a_worker_with_its_page_port_taken_says_so_in_its_reason_file(monkeypatch, mocker, tmp_path):
    """#610: the text the launcher shows, through the real probe and reason file."""
    reason_file = tmp_path / "worker-start.reason.json"
    monkeypatch.setenv(shared_start_failure.REASON_FILE_ENV, str(reason_file))
    mocker.patch.object(config, "UI_ENABLED", True)
    assert start_failure.report is shared_start_failure.report
    with _listener() as other:
        port = other.getsockname()[1]
        mocker.patch.object(config, "WAITRESS_UPSTREAM_PORT", port)
        event = mocker.Mock()
        event.wait.return_value = False

        with pytest.raises(SystemExit):
            port_check.check_or_exit(event, clock=_clock())

    assert shared_start_failure.read(reason_file) == (
        f"The worker could not start: another program is using port {port} on this computer.")
