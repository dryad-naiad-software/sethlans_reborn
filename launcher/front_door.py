# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's front door (its Caddy) while ``RUNNING`` (FR-CR-6, FR-CR-8, #540).

:func:`step` runs once per pass of ``running_children.step`` and never waits for a process:

* ``ALIVE`` and Caddy's supervisor has given up (its ``error_event`` is set, read fresh from
  ``supervision`` each pass; ``is_running()`` is not a signal): an unexpected stop, handled by the
  restart policy like any other component (a back-off, then ``PAUSED`` after the fifth within 10
  minutes, or the fifth with only start errors in between, over any time). One front-door stop is
  about four Caddy starts, because the supervisor already made its first start and 3 internal
  retries before it gave up; the log says so.
* ``ALIVE`` with no supervisor registered: the same stop, logged as an error.
* ``PENDING`` and due: the restart is ``stop_caddy()`` (takes and stops the old supervisor) and
  ``start_or_retarget`` (builds a fresh one; the old Caddy has given up, so this does not wait, and
  ``stop_caddy(timeout=1.0)`` guards an unforeseen live one). A start error counts as a stop; a start that does
  not raise makes it ``ALIVE``.
* Caddy runs only while the manager is ``ALIVE`` (issue #420): in any other state of the manager
  (``STARTING``, ``PENDING``, ``STOPPING``, ``PAUSED``, ``NOT_RESTARTABLE``, ``STOPPED``) Caddy is stopped
  and a front door that was ``ALIVE`` waits as ``PENDING`` due now (not a counted stop); once the manager
  is ``ALIVE`` again (it answered from its own listener) that start is due and Caddy starts. So a program
  that took the manager's port while it restarts never gets what Caddy forwards. Nothing starts while a
  quit is pending (read again just before the start).

The manager is probed directly on its Waitress port (``running_children.health_url``), never
through the front door, so a front door that is not ``ALIVE`` does not change the manager's
health or the reason given for a manager stop.
"""
from __future__ import annotations

import logging
from typing import Optional

from launcher import caddy_wiring, supervision
from launcher import component_state as cs
from launcher import restart_policy as rp
from launcher.loop_context import LoopContext
from shared.public_host import PublicHostError

logger = logging.getLogger(__name__)

CADDY_STARTS_PER_STOP = 4  # the supervisor's first start plus its 3 internal retries
RESTART_STOP_SECONDS = 1.0  # the old Caddy has given up and is gone; this guards an unforeseen live one
QUIT_STOP_SECONDS = 2.0  # Quit Manager: Caddy has no grace period, an open download must not hold it


def _problem() -> Optional[str]:
    """Why the front door is not really alive: ``missing`` (no supervisor registered) or ``gave_up``
    (its ``error_event`` is set); ``None`` when it is fine. Read fresh every time: a restart replaces it."""
    supervisor = supervision.get_caddy_supervisor()
    if supervisor is None:
        return "missing"
    return "gave_up" if supervisor.error_event.is_set() else None


def _enter_unexpected(ctx: LoopContext, now: float, why: str) -> None:
    """Record an unexpected stop and take the state the restart policy names."""
    decision = ctx.states.classify_stop(rp.FRONT_DOOR, None, now)
    ctx.states.enter(rp.FRONT_DOOR, cs.target_for(decision, now, why, rp.FRONT_DOOR))


def _port(ctx: LoopContext) -> int:
    return ctx.port if ctx.port is not None else caddy_wiring.configured_public_port()


def _start(ctx: LoopContext, now: float) -> None:
    """Stop the old Caddy and start a fresh one; the state follows the result."""
    caddy_wiring.stop_caddy(timeout=RESTART_STOP_SECONDS)
    try:
        caddy_wiring.start_or_retarget(_port(ctx))
    except PublicHostError as exc:  # names [server] host (#706)
        logger.warning("Could not start the front door: %s", exc)
        _enter_unexpected(ctx, now, f"The front door could not start: {exc}")
        return
    except Exception:  # noqa: BLE001 - a start error is an unexpected stop (FR-CR-6)
        logger.exception("Could not start the front door")
        _enter_unexpected(ctx, now, "The front door could not start; see launcher.log")
        return
    ctx.states.mark_alive(rp.FRONT_DOOR, now)
    logger.info("The front door started again")


def _hold(ctx: LoopContext, comp, now: float) -> None:
    """The manager is not ``ALIVE``: no Caddy now. A front door that was ``ALIVE`` waits, uncounted."""
    if supervision.get_caddy_supervisor() is not None:
        caddy_wiring.stop_caddy(timeout=RESTART_STOP_SECONDS)
    if comp.state == cs.ALIVE:
        ctx.states.enter(rp.FRONT_DOOR, cs.Target(cs.PENDING, due=now))


def step(ctx: LoopContext, now: float) -> None:
    """One pass over the front door (module doc)."""
    comp = ctx.states.get(rp.FRONT_DOOR)
    if comp is None:
        return
    if ctx.states.get(rp.MANAGER).state != cs.ALIVE:
        _hold(ctx, comp, now)
        return
    problem = _problem() if comp.state == cs.ALIVE else None
    if problem == "missing":
        logger.error("The front door is marked ALIVE but Caddy's supervisor is missing")
        _enter_unexpected(ctx, now, "The front door stopped")
    elif problem == "gave_up":
        logger.warning("The front door stopped: Caddy gave up (one front-door stop is about %d Caddy starts: "
                       "its first plus 3 retries)", CADDY_STARTS_PER_STOP)
        _enter_unexpected(ctx, now, "The front door stopped")
    elif ctx.states.start_due(rp.FRONT_DOOR, now) and supervision.quit_target() is None:
        _start(ctx, now)


def quit_manager(ctx: LoopContext) -> None:
    """Quit Manager: the front door is stopped with the manager and not restarted (FR-CR-6)."""
    if ctx.states.get(rp.FRONT_DOOR) is None:
        return
    caddy_wiring.stop_caddy(timeout=QUIT_STOP_SECONDS)
    ctx.states.enter(rp.FRONT_DOOR, cs.Target(cs.STOPPED))


def restart(ctx: LoopContext, now: float) -> None:
    """Restart Manager also restarts a front door that is not ``ALIVE`` (FR-CR-8): its stop list
    starts over, ``PAUSED`` or ``STOPPED`` is cleared and Caddy starts on the next pass."""
    comp = ctx.states.get(rp.FRONT_DOOR)
    if comp is None:
        return
    ctx.states.clear_history(rp.FRONT_DOOR)
    if comp.state != cs.ALIVE or _problem() is not None:  # a front door whose Caddy gave up is not alive
        ctx.states.enter(rp.FRONT_DOOR, cs.Target(cs.PENDING, due=now))
