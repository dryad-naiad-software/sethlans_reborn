# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #389: this machine's LAN IPv4 address (``shared.lan_address``).

A Windows machine with five adapters, four of them disconnected with
169.254 addresses, announced a disconnected adapter's address: the old
pick was the first non-loopback IPv4 in ``psutil.net_if_addrs()`` order.
The multicast ``setsockopt`` then failed and discovery was off.

psutil and the route socket are mocked; nothing touches the network.
The stubs use only names checked against psutil 7.0.0 on Windows
(``net_if_addrs()`` entries' ``family``/``address``, ``net_if_stats()``
entries' ``isup``) and the socket module (``connect``, ``getsockname``).
Addresses are RFC 5737 documentation addresses or made-up link-local ones.
"""
import socket
from types import SimpleNamespace

import pytest

from shared import lan_address

LAN = "192.0.2.10"
OTHER_LAN = "198.51.100.5"


def _v4(address):
    return SimpleNamespace(family=socket.AF_INET, address=address)


def _v6(address):
    return SimpleNamespace(family=socket.AF_INET6, address=address)


class _RouteSocket:
    """A UDP socket whose ``connect`` picks *source* (or fails); it has no send method."""

    def __init__(self, source=None, error=None):
        self.source = source
        self.error = error
        self.connected_to = None

    def __call__(self, *_args, **_kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def connect(self, address):
        self.connected_to = address
        if self.error is not None:
            raise self.error

    def getsockname(self):
        return (self.source, 50000)


def _no_route():
    return _RouteSocket(error=OSError(10051, "network is unreachable"))


def _patch(mocker, route, interfaces, up):
    """*interfaces*: name -> addresses (in order); *up*: name -> isup (missing = no stats)."""
    mocker.patch.object(lan_address.socket, "socket", route)
    mocker.patch.object(lan_address.psutil, "net_if_addrs", return_value=dict(interfaces))
    mocker.patch.object(
        lan_address.psutil, "net_if_stats",
        return_value={name: SimpleNamespace(isup=state) for name, state in up.items()},
    )


# The kind of layout in #389: disconnected adapters with link-local
# addresses listed before the one connected adapter.
_LAYOUT = {
    "Ethernet A": [_v4("169.254.10.20")],
    "Ethernet B": [_v4(LAN)],
    "Wi-Fi A": [_v4("169.254.30.40")],
    "Bluetooth A": [_v4("169.254.50.60")],
    "Loopback A": [_v4("127.0.0.1")],
}
_LAYOUT_UP = {
    "Ethernet A": False, "Ethernet B": True, "Wi-Fi A": False,
    "Bluetooth A": False, "Loopback A": True,
}


def test_389_adapter_layout_picks_the_connected_adapter(mocker):
    _patch(mocker, _no_route(), _LAYOUT, _LAYOUT_UP)
    assert lan_address.primary_ipv4() == LAN


@pytest.mark.parametrize(
    "route, expected",
    [(_RouteSocket(source=OTHER_LAN), OTHER_LAN), (_no_route(), LAN)],
    ids=["route", "scan"],
)
def test_no_name_lookup_on_either_path(mocker, route, expected):
    """#122: no host name lookup (it could block on mDNS for a long time)."""
    for name in ("gethostbyname", "getaddrinfo", "getfqdn"):
        mocker.patch.object(lan_address.socket, name, side_effect=AssertionError(f"{name} called"))
    _patch(mocker, route, {"eth0": [_v4(LAN)]}, {"eth0": True})
    assert lan_address.primary_ipv4() == expected


def test_scan_failure_of_any_kind_returns_none(mocker):
    mocker.patch.object(lan_address.socket, "socket", _no_route())
    mocker.patch.object(lan_address.psutil, "net_if_addrs", side_effect=RuntimeError("psutil broke"))
    warning = mocker.patch.object(lan_address.logger, "warning")
    assert lan_address.primary_ipv4() is None
    assert warning.call_args.kwargs.get("exc_info") is True


def test_link_local_on_an_up_interface_is_skipped(mocker):
    interfaces = {"Ethernet A": [_v4("169.254.10.20")], "Ethernet B": [_v4(LAN)]}
    _patch(mocker, _no_route(), interfaces, {"Ethernet A": True, "Ethernet B": True})
    assert lan_address.primary_ipv4() == LAN


def test_down_interface_listed_first_is_skipped(mocker):
    interfaces = {"Wi-Fi A": [_v4(OTHER_LAN)], "eth0": [_v4(LAN)]}
    _patch(mocker, _no_route(), interfaces, {"Wi-Fi A": False, "eth0": True})
    assert lan_address.primary_ipv4() == LAN


def test_route_socket_choice_wins_without_sending(mocker):
    route = _RouteSocket(source=OTHER_LAN)
    interfaces = {"eth0": [_v4(LAN)], "Wi-Fi A": [_v4(OTHER_LAN)]}
    _patch(mocker, route, interfaces, {"eth0": True, "Wi-Fi A": True})
    assert lan_address.primary_ipv4() == OTHER_LAN
    assert route.connected_to == lan_address.ROUTE_PROBE_ADDRESS


@pytest.mark.parametrize("source", ["127.0.0.1", "127.0.1.1", "169.254.10.20", "0.0.0.0"])
def test_route_socket_loopback_or_link_local_falls_back(mocker, source):
    _patch(mocker, _RouteSocket(source=source), _LAYOUT, _LAYOUT_UP)
    assert lan_address.primary_ipv4() == LAN


def test_nothing_suitable_returns_none(mocker):
    interfaces = {
        "Ethernet A": [_v4("169.254.10.20")],
        "Wi-Fi A": [_v4(OTHER_LAN)],
        "vEthernet (Default Switch)": [_v4("203.0.113.1")],
        "docker0": [_v4("203.0.113.2")],
        "No stats": [_v4("203.0.113.3")],
        "eth1": [_v6("2001:db8::5")],
        "lo": [_v4("127.0.0.1")],
    }
    up = {"Ethernet A": True, "Wi-Fi A": False, "vEthernet (Default Switch)": True,
          "docker0": True, "eth1": True, "lo": True}
    _patch(mocker, _RouteSocket(source="169.254.10.20"), interfaces, up)
    assert lan_address.primary_ipv4() is None
