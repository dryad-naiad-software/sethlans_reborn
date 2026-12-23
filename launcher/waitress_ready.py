# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Is the manager's own Waitress the one listening on its public app port? (issue #420)

Caddy starts only after this says yes, so it never forwards logins and worker
tokens to a program that took the port before the manager did. A listening
port is not enough (that program listens too), and nothing is sent to the
listener: the operating system says which process owns the listening socket,
and it must be the manager the launcher started or one of its descendants
(``run_manager --dev`` serves from a child, and a venv ``python.exe`` on
Windows is a launcher stub that starts the real interpreter).

* Linux: ``psutil.Process.net_connections`` reads ``/proc/<pid>/fd`` and
  ``/proc/net``; it works for a process of the same user, so no elevation.
* Windows: it reads the TCP table (``GetExtendedTcpTable``) and filters by
  pid; no elevation for a process the launcher started.
* macOS: it uses ``proc_pidinfo`` on the one pid; for a process of the same
  user it needs no root (only the machine-wide ``psutil.net_connections``
  does, which is not used).

The worker is asked about in the same way but without a port (issue #610): only the worker knows its
port, so any listener of its own process tree on ``127.0.0.1`` counts.

The check is scoped to that one child's process tree and to ``127.0.0.1``, which is why the
Windows status ``NONE`` (a listener with no peer) is accepted. Limits: Waitress sets ``SO_REUSEADDR``,
so on Windows a program of the same OS user could co-listen; such a program can already read the
secret, which is outside the threat model. Caddy may also forward for up to one loop pass after the
manager dies, until the next pass stops it.

A process that cannot be read (``AccessDenied``) or has gone is "not ready",
never "ready"; the caller's own ``poll()`` ends the wait for a manager that
exited.
"""

from __future__ import annotations

import logging
import socket
import subprocess
import time
from typing import Callable, Optional

import psutil

logger = logging.getLogger(__name__)

POLL_INTERVAL = 0.25
# Windows (psutil 7.0 on Windows 11, seen on this project's dev machine) reports a listening TCP
# socket as ``NONE``, with no remote address; Linux and macOS say ``LISTEN``. A TCP socket with no
# peer on the one loopback address and port is the listener either way.
_LISTENING = (psutil.CONN_LISTEN, psutil.CONN_NONE)
LOOPBACK = "127.0.0.1"


def _listens(proc: psutil.Process, port: Optional[int]) -> bool:
    """True when ``proc`` itself has a listening socket on ``127.0.0.1:port`` (``None``: any port)."""
    try:
        sockets = proc.net_connections(kind="inet")
    except (psutil.Error, OSError, RuntimeError):  # not readable now: not ready, asked again
        return False
    return any(
        conn.type == socket.SOCK_STREAM and not conn.raddr and conn.status in _LISTENING
        and conn.laddr and port in (None, conn.laddr.port) and conn.laddr.ip == LOOPBACK
        for conn in sockets
    )


def listener_is_ours(pid: int, port: Optional[int] = None) -> bool:
    """True when ``127.0.0.1:port`` is listened on by process ``pid`` or one of its descendants.

    Without ``port``: they listen on some port of ``127.0.0.1`` (the worker, #610).
    """
    try:
        root = psutil.Process(pid)
        family = [root, *root.children(recursive=True)]
    except (psutil.Error, OSError, RuntimeError):  # not readable now: not ready, asked again
        return False
    return any(_listens(proc, port) for proc in family)


def wait_until_listening(
    port: int,
    proc: subprocess.Popen,
    timeout: Optional[float] = 30.0,
    wait: Callable[[float], bool] = time.sleep,
) -> bool:
    """Block until ``proc``'s own listener is on ``port``.

    ``False`` when ``proc`` ended, ``timeout`` passed (``None``: no limit) or
    ``wait(seconds)``, the pause between checks, returned ``True`` (a stop signal).
    """
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        if proc.poll() is not None:
            logger.warning("The manager ended (code %s) before it listened on port %d", proc.returncode, port)
            return False
        if listener_is_ours(proc.pid, port):
            return True
        if deadline is not None and time.monotonic() >= deadline:
            logger.warning("The manager did not listen on port %d within %.0f s", port, timeout)
            return False
        if wait(POLL_INTERVAL):
            return False
