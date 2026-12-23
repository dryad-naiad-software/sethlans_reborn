# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The executor harness's Zen ports: one checked port for each slot."""
import socket

from tests.integration.worker.unreal_executor._harness import PORT_RANGE, free_port


def test_a_pair_with_its_second_port_taken_is_skipped():
    """#622: slot 1 uses the port after slot 0's, so a pair is free only when both of its ports are."""
    base = free_port()
    with socket.socket() as other:
        other.bind(('127.0.0.1', base + 1))
        other.listen()
        got = free_port(start=base)
    assert got != base
    assert got in PORT_RANGE and got + 1 in PORT_RANGE
