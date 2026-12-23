# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Is another program using a loopback port this program is about to bind? (issue #610)

The launcher asks for the manager's two Waitress ports, the worker for its
page's. A port counts as taken only when it is still busy after
:data:`TAKEN_AFTER_SECONDS` of repeated checks, because an earlier process may
be ending. Nothing connects to the port: ``shared.port_probe`` binds it (see
there for Windows and ``TIME_WAIT``). Stdlib only; clock and waits are the
caller's.
"""
from __future__ import annotations

from typing import Callable, Dict, Iterable, Optional, Tuple

from shared import port_probe

TAKEN_AFTER_SECONDS = 2.0
POLL_SECONDS = 0.25
INTERRUPTED = 0  # wait_until_free: the wait was broken off (never a port that can be taken)


def is_free_on_loopback(port: int) -> bool:
    """True when ``127.0.0.1:port`` can be bound now."""
    return port_probe.port_is_free("127.0.0.1", port)


def check_ports(ports: Iterable[int], busy_since: Dict[int, float], now: float) -> Tuple[bool, Optional[int]]:
    """One check of ``ports``: ``(all free, the first port that is taken or None)``.

    ``busy_since`` keeps when each busy port was first seen busy, between calls;
    a port that is free again is forgotten. A number that is no port is not
    checked: what is done with such a setting is the program's own business.
    """
    free, taken = True, None
    for port in ports:
        if not 0 < port <= 65535 or is_free_on_loopback(port):
            busy_since.pop(port, None)
            continue
        free = False
        if now - busy_since.setdefault(port, now) >= TAKEN_AFTER_SECONDS and taken is None:
            taken = port
    return free, taken


def wait_until_free(ports: Iterable[int], clock: Callable[[], float],
                    wait: Callable[[float], object]) -> Optional[int]:
    """Block until every port is free (``None``) or one is taken (its number).

    ``wait(seconds)`` pauses between checks; a true answer breaks off with
    :data:`INTERRUPTED`.
    """
    ports, busy_since = tuple(ports), {}
    while True:
        free, taken = check_ports(ports, busy_since, clock())
        if free or taken is not None:
            return taken
        if wait(POLL_SECONDS):
            return INTERRUPTED
