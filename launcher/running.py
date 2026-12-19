# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``RUNNING`` state (FR-LN-1, FR-RS-1, FR-CR-2, FR-CR-8).

:func:`run` watches the tray and the children until something moves the
loop on:

* tray requests, quit beating reset beating restart
  (``loop_decisions.ipc_precedence``):
  - Quit: everything stops (``QuitRequested``), except Quit Manager
    while the worker is, or is about to be, running (``worker_remains``),
    which stops the manager only and cancels its pending restart;
  - Reset: ``reset_setup.reset_running``, then ``SETUP`` with a fresh
    token;
  - Restart: the manager alone (``running_children.restart``: a live
    process is stopped without waiting and a fresh one starts once it is
    gone), or with target ``all`` both, through ``STARTING`` again;
* the children, once per pass (``running_children.step``): one that
  ended on its own is restarted after a back-off or paused
  (``restart_policy``), and the loop leaves ``RUNNING`` for ``SETUP``
  (the manager has no admin) or ``FAILED`` (nothing of the mode works).
  Nothing in a pass waits, so Quit, Reset and Restart always get through.
"""
from __future__ import annotations

import logging
from typing import Optional

from launcher import reset_setup, running_children, supervision
from launcher import component_state as cs
from launcher import loop_decisions as ld
from launcher import restart_policy as rp
from launcher.health_probe import QuitRequested
from launcher.loop_context import LoopContext
from shared.topology import has_manager

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.5
TARGET_MANAGER = "manager"
TARGET_ALL = "all"
MANAGER_QUIT_NOTE = "The manager was stopped from the tray"


def _handle_quit(ctx: LoopContext) -> None:
    """Raise for a full quit. Quit Manager while the worker is, or is on its way to being,
    running stops only the manager without waiting (its handle stays in ``ctx.manager`` while
    it is ``STOPPING``), cancels its pending restart and never touches the worker; the request
    is then cleared, unless a full quit came in meanwhile."""
    target = supervision.quit_target()
    if target is None:
        return
    if target == TARGET_MANAGER and ctx.states.worker_remains():
        running_children.stop_component(ctx, rp.MANAGER, ctx.clock(), cs.Target(cs.STOPPED, reason=MANAGER_QUIT_NOTE))
        supervision.stop_broadcaster(ctx.params_dir)
        if supervision.clear_manager_quit():
            return
    raise QuitRequested()


def _restart(ctx: LoopContext, target: str) -> Optional[ld.Decision]:
    if target == TARGET_ALL:
        return running_children.restart_all(ctx, ctx.mode)
    if has_manager(ctx.mode):
        running_children.restart(ctx, rp.MANAGER, ctx.clock())
    else:
        logger.info("Restart of the manager asked in %s mode; nothing to restart", ctx.mode)
    return None


def _act(ctx: LoopContext, action) -> Optional[ld.Decision]:
    name, target = action
    if name == ld.IPC_QUIT:
        supervision.request_quit(target)
        _handle_quit(ctx)
        return None
    if name == ld.IPC_RESET:
        reset_setup.reset_running(ctx)
        return ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH)
    return _restart(ctx, target)


def run(ctx: LoopContext) -> ld.Decision:
    """Watch until a reset or a full restart (the next decision) or a quit (raises)."""
    while True:
        running_children.reap(ctx)  # first: a worker that just crashed is about to restart, so it remains
        _handle_quit(ctx)
        action = ld.ipc_precedence(*ctx.consume_markers())
        if action is not None:
            nxt = _act(ctx, action)
            if nxt is not None:
                return nxt
        nxt = running_children.step(ctx)
        if nxt is not None:
            return nxt
        supervision.wait_or_quit(POLL_SECONDS)
