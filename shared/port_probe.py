# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Is a TCP port free to listen on? One port probe (stdlib only, issue #350).

Setup mode (``sethlans_manager.setup_mode.net``) and the launcher's setup
port (``launcher.setup_port``) both ask here.

For the any-address (``0.0.0.0``, ``::`` or empty) the port is free only
when both of these binds succeed, so a listener on any one address of
either family counts as busy (a listener on ``127.0.0.1`` or ``::1``
included):

* ``0.0.0.0`` (IPv4);
* ``[::]`` dual-stack (``IPV6_V6ONLY`` off). A host without IPv6
  (``EAFNOSUPPORT``, ``EADDRNOTAVAIL``, or no ``AF_INET6`` at all) skips
  this one.

For any other host, that one address is bound (a name as IPv4).

On Windows every probe socket sets ``SO_EXCLUSIVEADDRUSE``: without it a
bind can succeed next to a listener that did not ask for exclusive use.

On POSIX every probe socket sets ``SO_REUSEADDR``, as Caddy (Go) does, so
server-side ``TIME_WAIT`` sockets (connections Caddy just closed) do not
count as busy (issue #569); without it a port that just served a page
was reported busy and setup moved to another port. A real listener still
counts:

* Linux: a bind with ``SO_REUSEADDR`` still fails while any socket
  LISTENs on an overlapping address of the port (the listener need not
  set the option), so the two wildcard binds see a listener on
  ``127.0.0.1`` or ``::1`` too.
* macOS and the BSDs: ``SO_REUSEADDR`` lets a wildcard bind succeed next
  to a listener on one specific address (and the reverse); only a bind
  of the very same address fails. So there the any-address check also
  binds ``127.0.0.1`` and ``::1`` themselves, which catches a loopback
  listener.

"A listener on any one address counts as busy" holds on Linux; on
macOS/BSD it holds for loopback and the wildcard only. Two gaps there,
both harmless since Caddy could bind anyway: a LAN-only listener, and a
specific-host probe not seeing a wildcard listener.
"""
from __future__ import annotations

import errno
import ipaddress
import os
import socket
import sys

ANY_HOSTS = frozenset({"", "0.0.0.0", "::"})
_NO_IPV6 = frozenset({errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL, getattr(errno, "WSAEAFNOSUPPORT", -1)})


def _new_socket(family: int) -> socket.socket:
    sock = socket.socket(family, socket.SOCK_STREAM)
    if os.name == "nt":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    return sock


def _binds(family: int, address: str, port: int) -> bool:
    with _new_socket(family) as sock:
        try:
            sock.bind((address, port))
        except OSError:
            return False
    return True


def _ipv6_binds(port: int, address: str = "::") -> bool:
    """The dual-stack ``[::]`` bind (or ``address``); True on a host without IPv6."""
    if not socket.has_ipv6:
        return True
    try:
        sock = _new_socket(socket.AF_INET6)
    except OSError as exc:
        if exc.errno in _NO_IPV6:
            return True
        raise
    with sock:
        try:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            sock.bind((address, port))
        except OSError as exc:
            return exc.errno in _NO_IPV6
    return True


def _any_address_free(port: int) -> bool:
    if not (_binds(socket.AF_INET, "0.0.0.0", port) and _ipv6_binds(port)):
        return False
    if os.name == "nt" or sys.platform.startswith("linux"):
        return True
    # BSD semantics: SO_REUSEADDR hides a loopback listener from the wildcard binds.
    return _binds(socket.AF_INET, "127.0.0.1", port) and _ipv6_binds(port, "::1")


def port_is_free(host: str, port: int) -> bool:
    """True when a TCP listener could bind ``host:port`` now (see the module doc)."""
    host = host.strip().strip("[]")
    if host in ANY_HOSTS:
        return _any_address_free(port)
    try:
        family = socket.AF_INET6 if ipaddress.ip_address(host).version == 6 else socket.AF_INET
    except ValueError:  # a name, not an address literal
        family = socket.AF_INET
    return _binds(family, host, port)
