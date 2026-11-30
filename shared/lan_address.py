# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
This machine's LAN IPv4 address: the one address other machines reach it on.

Used for the manager's multicast announcement (its ``IP_MULTICAST_IF``
interface and the advertised ``ip``) and for the worker's own address in
its heartbeat and worker page link. Pure Python, the same on every OS.

Order (#389):

1. The OS's routing choice: the source address of a UDP socket
   "connected" to a non-local address. ``connect()`` on a UDP socket
   only picks a route; nothing is sent.
2. Otherwise the first IPv4 on an interface that is up, in
   ``psutil.net_if_addrs()`` order, skipping known virtual bridges.

Never a loopback (127/8) or link-local (169.254/16) address: a
disconnected adapter often keeps a 169.254 address, and the OS will not
send multicast on it.
"""
import ipaddress
import logging
import socket
from typing import Optional

import psutil

logger = logging.getLogger(__name__)

# TEST-NET-1 (RFC 5737): never a real host, so the route the OS picks for
# it is the default route. The port is never used; nothing is sent.
ROUTE_PROBE_ADDRESS = ("192.0.2.1", 9)

# Interface name prefixes of virtual bridges whose addresses other
# machines cannot reach (Docker, Linux bridges and veth pairs, Hyper-V).
VIRTUAL_BRIDGE_PREFIXES = ("docker", "br-", "veth", "vEthernet")


def is_usable_ipv4(address: str) -> bool:
    """True for an IPv4 literal that is not loopback, link-local or ``0.0.0.0``."""
    try:
        parsed = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return not (parsed.is_loopback or parsed.is_link_local or parsed.is_unspecified)


def route_ipv4() -> Optional[str]:
    """The source address the OS routes LAN traffic from, or ``None``.

    ``None`` when there is no route (no default gateway) or the OS picks
    a loopback or link-local address.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(ROUTE_PROBE_ADDRESS)
            address = sock.getsockname()[0]
    except OSError as exc:
        logger.debug("No routed IPv4 source address: %s", exc)
        return None
    if not is_usable_ipv4(address):
        logger.debug("Routed source address %s is not a LAN address; skipped", address)
        return None
    return address


def scan_ipv4() -> Optional[str]:
    """The first usable IPv4 on an interface that is up, or ``None``.

    An interface missing from ``psutil.net_if_stats()`` cannot be shown
    to be up, so it is skipped too.
    """
    # Any exception, not just OSError: the worker calls this from its
    # heartbeat and status page, and a psutil failure must give "no
    # address", never an error out of those paths.
    try:
        interfaces = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
    except Exception:
        logger.warning("Could not list the network interfaces", exc_info=True)
        return None
    for name, addrs in interfaces.items():
        if name.startswith(VIRTUAL_BRIDGE_PREFIXES):
            continue
        stat = stats.get(name)
        if stat is None or not stat.isup:
            continue
        for addr in addrs:
            if addr.family == socket.AF_INET and is_usable_ipv4(addr.address):
                return addr.address
    return None


def primary_ipv4() -> Optional[str]:
    """This machine's LAN IPv4 address (see the module docstring), or ``None``."""
    return route_ipv4() or scan_ipv4()
