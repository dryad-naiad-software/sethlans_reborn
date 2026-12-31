# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Why the worker takes no jobs right now, as the heartbeat reports it (worker management WM-PA-2).

``verdict()`` is worked out once per main-loop pass and is the same verdict
the polling gate uses (``agent_loop._should_skip_polling`` receives it), so
the idle check runs once per pass: ``paused``, ``outside_hours`` (the
claim-window schedule says no), ``in_use`` (the idle gate says the machine is
in use) or ``None``. The checks run in that order and the first that holds wins.

The hold goes to the manager on the heartbeat only; the anonymous worker page
status does not show it (``in_use`` would tell anyone on the network whether
someone is at the machine).
"""
import logging
from typing import Optional

from sethlans_worker_agent import job_processor, render_rules

logger = logging.getLogger(__name__)

PAUSED = "paused"
OUTSIDE_HOURS = "outside_hours"
IN_USE = "in_use"


def verdict() -> Optional[str]:
    """The hold of this loop pass, or ``None``; a failing check is logged and means no hold."""
    try:
        return _verdict()
    except Exception:  # noqa: BLE001 - a broken schedule or idle check must never skip the heartbeat
        logger.exception("Worker: the hold check failed; reporting no hold.")
        return None


def _verdict() -> Optional[str]:
    if job_processor.is_paused():
        return PAUSED
    from sethlans_worker_agent.idle_detection import is_idle, schedule
    rules = render_rules.current()  # one set for the whole verdict, also when somebody saves meanwhile
    if not schedule.is_inside_claim_window(rules.window):
        return OUTSIDE_HOURS
    if schedule.overrides_idle_detection(rules.window):  # inside the window and it overrides the idle gate
        return None
    return None if is_idle(rules) else IN_USE
