# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A TCP port for a test that is free on every address, not only on the one the system chose it for (#636)."""
import socket

import pytest

from shared.port_probe import port_is_free


def port_free_everywhere(family: int = socket.AF_INET, address: str = "127.0.0.1") -> int:
    """A port the system chose for ``address`` that ``port_is_free`` also calls free on ``0.0.0.0``.

    The system promises the number on ``address`` only; another program can hold it on another one.
    """
    for _ in range(10):
        with socket.socket(family, socket.SOCK_STREAM) as chooser:
            chooser.bind((address, 0))
            port = chooser.getsockname()[1]
        if port_is_free("0.0.0.0", port):
            return port
    pytest.fail("none of 10 ports the system chose was free on every address")
