# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker page's loopback port is checked before anything of the page starts (issue #610).

Only the worker knows the port (environment, ``config.json``, ``config.ini``,
default), so it checks it itself, as ``shared.port_wait`` says. A taken port
ends the worker with a start failure the launcher shows. With the page
disabled the worker binds nothing of its own, so nothing is checked.
"""
import logging
import sys
import threading
import time

from sethlans_worker_agent import config, start_failure
from shared import port_wait

logger = logging.getLogger(__name__)


def check_or_exit(shutdown_event: threading.Event, clock=time.monotonic) -> bool:
    """True to go on; False when a shutdown was asked during the wait. Exits 1 on a taken port."""
    if not config.UI_ENABLED:
        return True
    taken = port_wait.wait_until_free((config.WAITRESS_UPSTREAM_PORT,), clock, shutdown_event.wait)
    if taken is None:
        return True
    if taken == port_wait.INTERRUPTED:
        return False
    reason = f"The worker could not start: another program is using port {taken} on this computer."
    logger.critical("%s", reason)
    start_failure.report(reason)
    sys.exit(1)
