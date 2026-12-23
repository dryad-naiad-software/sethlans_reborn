# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
No manager is started while another program uses one of its loopback ports (issue #610).

Checked before every start of the manager (``starting``, and a restart in
``running_children``), so a manager that could never serve does not migrate or
run its first start on live data. A port is taken as ``shared.port_wait`` says.
Setup mode is not checked here.
"""
from __future__ import annotations

import logging
from typing import Tuple

from launcher import caddy_wiring
from launcher import restart_policy as rp
from launcher.component_state import Components
from shared import port_wait

logger = logging.getLogger(__name__)


def ports() -> Tuple[int, int]:
    """The manager's own loopback ports: Waitress public and internal."""
    return tuple(caddy_wiring.loopback_ports()[1:])


def taken_reason(port: int) -> str:
    return f"The manager could not start: another program is using port {port} on this computer."


def holds_back(states: Components, now: float) -> bool:
    """``RUNNING``, one check and no wait: True while the due manager start stays pending.

    Once a port is taken the manager's reason says so. It is no stop of a
    manager, so the restart limit is not touched and the start is tried again
    on every pass until the port is free.
    """
    free, taken = port_wait.check_ports(ports(), states.get(rp.MANAGER).port_busy_since, now)
    if taken is not None and states.note_reason(rp.MANAGER, taken_reason(taken)):
        logger.warning("%s", taken_reason(taken))
    return not free
