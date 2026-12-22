# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A ``STOPPING`` child, one pass at a time (FR-CR-3): gone, killed once ``kill_at`` passed, or reported."""
from __future__ import annotations

import logging

from launcher import child_stop, supervision
from launcher import restart_policy as rp
from launcher.loop_context import LoopContext

logger = logging.getLogger(__name__)

SURVIVOR_LOG_SECONDS = 60.0


def _gone(ctx: LoopContext, name: str) -> None:
    setattr(ctx, name, None)
    if name == rp.MANAGER:
        supervision.stop_broadcaster(ctx.params_dir)
    ctx.states.finish_stop(name)


def _kill(ctx: LoopContext, name: str, proc, now: float) -> None:
    comp = ctx.states.get(name)
    comp.killed, comp.warned_at = True, now
    logger.warning("The %s did not stop in time; killing it", name)
    try:
        child_stop.kill(proc)
    except OSError as exc:
        logger.warning("kill() on the %s failed: %s", name, exc)


def stopping(ctx: LoopContext, name: str, proc, now: float) -> None:
    """One pass over a ``STOPPING`` child: gone takes its next state; still there, killed once."""
    comp = ctx.states.get(name)
    if proc is None or proc.poll() is not None:
        _gone(ctx, name)
    elif now >= comp.kill_at and not comp.killed:
        _kill(ctx, name, proc, now)
    elif comp.killed and now - comp.warned_at >= SURVIVOR_LOG_SECONDS:  # never silent
        comp.warned_at = now
        logger.error("The %s (pid %s) is still running after kill()", name, proc.pid)
