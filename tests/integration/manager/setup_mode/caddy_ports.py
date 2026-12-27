# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Ports for a test's Caddy (issue #767). Standard library only.

A Caddy site without a ``bind`` line listens on every address, so a port is
taken only when it is free on the IPv4 and IPv6 wildcard. The sockets are
bound, never listened on, so no firewall asks. Another program can still take
the port before Caddy does: :func:`start_with_new_ports` then tries again.
"""
import errno
import os
import socket

START_TRIES = 3
# What Caddy prints for a taken port: Linux and macOS, then Windows.
IN_USE_TEXTS = ("address already in use", "Only one usage of each socket address")
_TAKEN = (errno.EADDRINUSE, errno.EACCES)


def _bind(family, host: str, port: int, held: list) -> int:
    sock = socket.socket(family, socket.SOCK_STREAM)
    held.append(sock)
    if os.name == "nt":
        # Without it Windows binds a wildcard beside a listener on one address.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    if family == socket.AF_INET6:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    sock.bind((host, port))
    return sock.getsockname()[1]


def claim_port(port: int, held: list):
    """
    ``port`` (0: any) bound on every address, or ``None`` when some program has it.

    The sockets are added to ``held``; the caller closes them.
    """
    try:
        port = _bind(socket.AF_INET, "0.0.0.0", port, held)
    except OSError as exc:
        if exc.errno in _TAKEN:
            return None
        raise
    if socket.has_ipv6:
        try:
            _bind(socket.AF_INET6, "::", port, held)
        except OSError as exc:
            if exc.errno in _TAKEN:
                return None
            # Any other error: this machine has no usable IPv6.
    return port


def spare_ports(count: int, taken) -> list:
    """``count`` ports free on every address, distinct from each other and from every port in ``taken``."""
    ports, held = [], []
    try:
        for _ in range(count + len(taken) + 100):
            if len(ports) == count:
                return ports
            port = claim_port(0, held)  # held until the end, so none is given twice
            if port is not None and port not in taken and port not in ports:
                ports.append(port)
        raise RuntimeError(f"found only {len(ports)} of {count} free ports")
    finally:
        for sock in held:
            sock.close()


def start_with_new_ports(start, tries: int = START_TRIES):
    """
    ``start()``, again when Caddy says an address is in use, ``tries`` times in all.

    ``start`` picks its ports, starts Caddy, and raises ``RuntimeError`` with
    Caddy's output, having stopped what it started. Any other failure is raised
    at once.
    """
    for left in reversed(range(tries)):
        try:
            return start()
        except RuntimeError as exc:
            if not left or not any(text in str(exc) for text in IN_USE_TEXTS):
                raise
