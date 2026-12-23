# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher starts Caddy only once the manager's own process listens (issue #420)."""

from __future__ import annotations

import socket
import subprocess
import sys

import psutil
import pytest

from launcher import waitress_ready

PORT = 8090


class _Proc:
    def __init__(self, code=None, pid=4242):
        self.returncode, self.pid = code, pid

    def poll(self):
        return self.returncode


def _conn(port=PORT, ip="127.0.0.1", status=psutil.CONN_LISTEN, peer=(), kind=socket.SOCK_STREAM):
    return type("Conn", (), {"status": status, "type": kind, "raddr": peer,
                             "laddr": type("Addr", (), {"ip": ip, "port": port})()})()


@pytest.fixture
def tree(mocker):
    """``psutil.Process(pid)`` and its descendants, each with the connections given for it."""
    def make(root_conns, child_conns=None):
        root, child = mocker.MagicMock(), mocker.MagicMock()
        root.net_connections.return_value = root_conns
        child.net_connections.return_value = child_conns or []
        root.children.return_value = [child]
        mocker.patch.object(waitress_ready.psutil, "Process", return_value=root)
        return root, child
    return make


def test_the_managers_own_listener_is_accepted(tree):
    """#420: the manager itself listening on the public port is ready."""
    tree([_conn()])
    assert waitress_ready.listener_is_ours(1, PORT)


def test_a_listener_the_os_reports_as_none_is_accepted(tree):
    """#420: Windows reports a listening TCP socket with status NONE and no peer."""
    tree([_conn(status=psutil.CONN_NONE)])
    assert waitress_ready.listener_is_ours(1, PORT)


def test_a_descendants_listener_is_accepted(tree):
    """#420: ``--dev`` and the Windows venv stub serve from a child process."""
    tree([], [_conn()])
    assert waitress_ready.listener_is_ours(1, PORT)


@pytest.mark.parametrize("conn", [
    pytest.param(_conn(port=9999), id="other-port"),
    pytest.param(_conn(ip="0.0.0.0"), id="other-address"),  # noqa: S104
    pytest.param(_conn(status=psutil.CONN_ESTABLISHED, peer=("127.0.0.1", 5)), id="connected"),
    pytest.param(_conn(kind=socket.SOCK_DGRAM), id="udp"),
])
def test_a_socket_that_is_not_the_listener_is_not_ready(tree, conn):
    """#420: only a LISTEN socket on 127.0.0.1 and the port counts."""
    tree([conn], [conn])
    assert not waitress_ready.listener_is_ours(1, PORT)


@pytest.mark.parametrize(("conn", "ours"), [
    pytest.param(_conn(port=9999), True, id="any-port"),
    pytest.param(_conn(ip="0.0.0.0"), False, id="other-address"),  # noqa: S104
])
def test_without_a_port_any_loopback_listener_of_the_tree_counts(tree, conn, ours):
    """#610: the worker's test of having bound something on 127.0.0.1."""
    tree([], [conn])
    assert waitress_ready.listener_is_ours(1) is ours


def test_a_process_that_cannot_be_read_is_not_ready(tree, mocker):
    """#420: AccessDenied and NoSuchProcess mean not ready, never ready."""
    root, child = tree([_conn()])
    root.net_connections.side_effect = psutil.AccessDenied()
    child.net_connections.side_effect = psutil.NoSuchProcess(2)
    assert not waitress_ready.listener_is_ours(1, PORT)
    waitress_ready.psutil.Process.side_effect = psutil.NoSuchProcess(1)
    assert not waitress_ready.listener_is_ours(1, PORT)


@pytest.mark.parametrize("call", ["children", "net_connections"])
def test_a_raw_os_error_from_psutil_is_not_ready(tree, call):
    """#610: an error psutil does not wrap, while listing the tree or reading sockets, is "not ready"."""
    root, _child = tree([_conn()])
    getattr(root, call).side_effect = OSError("unreadable")

    assert not waitress_ready.listener_is_ours(1)


def test_the_wait_ends_when_the_manager_ended(mocker):
    """#420: a manager that exited (it could not bind) ends the wait at once."""
    check = mocker.patch.object(waitress_ready, "listener_is_ours", return_value=True)
    assert not waitress_ready.wait_until_listening(PORT, _Proc(code=1), timeout=30)
    check.assert_not_called()


def test_the_wait_returns_once_the_listener_is_ours(mocker):
    """#420: not ready, then ready; the pause runs between checks."""
    mocker.patch.object(waitress_ready, "listener_is_ours", side_effect=[False, False, True])
    pauses = []
    assert waitress_ready.wait_until_listening(PORT, _Proc(), timeout=30, wait=lambda s: pauses.append(s))
    assert pauses == [waitress_ready.POLL_INTERVAL] * 2


def test_the_wait_gives_up_at_its_timeout_and_on_a_stop(mocker):
    """#420: a zero timeout is one check; a stop signal ends an unlimited wait."""
    mocker.patch.object(waitress_ready, "listener_is_ours", return_value=False)
    assert not waitress_ready.wait_until_listening(PORT, _Proc(), timeout=0)
    assert not waitress_ready.wait_until_listening(PORT, _Proc(), timeout=None, wait=lambda _s: True)


_CHILD = (
    "import socket, sys\n"
    "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\n"
    "print(s.getsockname()[1], flush=True)\n"
    "sys.stdin.read()\n"
)


def test_a_real_child_is_ours_and_a_program_holding_the_port_is_not():
    """#420: against real sockets, without elevation. A listener in this process (the squatter,
    which would even answer) is not the child's; the child's own listener is."""
    with socket.socket() as squatter:
        squatter.bind(("127.0.0.1", 0))
        squatter.listen()
        squatter_port = squatter.getsockname()[1]
        child = subprocess.Popen([sys.executable, "-c", _CHILD], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            child_port = int(child.stdout.readline())
            assert waitress_ready.listener_is_ours(child.pid, child_port)
            assert not waitress_ready.listener_is_ours(child.pid, squatter_port)
        finally:
            child.stdin.close()
            child.wait(timeout=10)
