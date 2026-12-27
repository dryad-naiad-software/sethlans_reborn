# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The port picker and start retry of the tests' Caddy (issue #767)."""
import socket
from unittest import mock

import pytest

from tests.integration.manager.setup_mode import caddy_ports

IN_USE = [
    "Caddy exited 1\nlisten tcp :5: bind: address already in use",
    "Caddy exited 1\nlisten tcp :5: bind: Only one usage of each socket address (protocol) is permitted.",
]


@pytest.mark.parametrize("message", IN_USE, ids=["posix", "windows"])
def test_in_use_twice_then_good(message):
    """#767: a start that loses its port is tried again."""
    start = mock.Mock(side_effect=[RuntimeError(message), RuntimeError(message), "served"])
    assert caddy_ports.start_with_new_ports(start) == "served"
    assert start.call_count == 3


@pytest.mark.parametrize("message, calls", [(IN_USE[0], 3), ("Caddy exited 1\nbad Caddyfile", 1)],
                         ids=["in-use-every-time", "another-error"])
def test_failure_is_reported(message, calls):
    """#767: three tries at most; any other failure is reported at once."""
    start = mock.Mock(side_effect=RuntimeError(message))
    with pytest.raises(RuntimeError) as caught:
        caddy_ports.start_with_new_ports(start)
    assert str(caught.value) == message
    assert start.call_count == calls


@pytest.mark.parametrize("family, host", [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")],
                         ids=["ipv4", "ipv6"])
def test_a_port_held_on_one_address_is_not_spare(family, host):
    """#767: a port in use on any one address is refused, not only on 127.0.0.1."""
    held = []
    try:
        try:
            holder = socket.socket(family, socket.SOCK_STREAM)
            held.append(holder)
            holder.bind((host, 0))
        except OSError:
            pytest.skip(f"no {host} on this machine")
        assert caddy_ports.claim_port(holder.getsockname()[1], held) is None
    finally:
        for sock in held:
            sock.close()
