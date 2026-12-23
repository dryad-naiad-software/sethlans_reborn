# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``RUNNING`` state (FR-LN-1, FR-RS-1, FR-CR-2, FR-CR-8).

:func:`run` watches the tray and the children until something moves the
loop on:

* tray requests, quit beating reset beating restart (``_handle_requests``; both restart
  markers in one pass run as the two single restarts, and a Restart Worker with a Quit Manager
  that keeps the worker runs after it; a request a stronger one beat is logged):
  - Quit: everything stops (``QuitRequested``), except Quit Manager
    while the worker is, or is about to be, running (``worker_remains``),
    which stops the manager only and cancels its pending restart;
  - Reset: ``reset_setup.reset_running``, then ``SETUP`` with a fresh
    token;
  - Restart: the manager alone (``running_children.restart``: a live
    process is stopped without waiting and a fresh one starts once it is
    gone; a front door that is not ``ALIVE`` starts again too), the worker
    alone (Restart Worker, its own marker), or with target ``all`` both,
    through ``STARTING`` again;
* the children, once per pass (``running_children.step``): one that
  ended on its own is restarted after a back-off or paused
  (``restart_policy``), and the loop leaves ``RUNNING`` for ``SETUP``
  (the manager has no admin) or ``FAILED`` (nothing of the mode works).
  Nothing in a pass waits for a process, so Quit, Reset and Restart always get through. Two short
  exceptions: the front-door restart runs in the pass but does not wait, because the old Caddy is
  already gone (``front_door``), and Quit Manager waits normally about 2 s for a live Caddy.
"""
from __future__ import annotations

import logging
from typing import Optional

from launcher import children_record, front_door, login_control, reset_setup, running_children, supervision
from launcher import component_state as cs
from launcher import loop_decisions as ld
from launcher import restart_policy as rp
from launcher.health_probe import QuitRequested
from launcher.loop_context import LoopContext
from shared.topology import has_manager, has_worker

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
        front_door.quit_manager(ctx)
        if supervision.clear_manager_quit():
            return
    raise QuitRequested()


def _restart(ctx: LoopContext, target: str) -> Optional[ld.Decision]:
    if target == TARGET_ALL:
        return running_children.restart_all(ctx, ctx.mode)
    if has_manager(ctx.mode):
        now = ctx.clock()
        running_children.restart(ctx, rp.MANAGER, now)
        front_door.restart(ctx, now)
    else:
        logger.info("Restart of the manager asked in %s mode; nothing to restart", ctx.mode)
    return None


def _restart_worker(ctx: LoopContext) -> None:
    if has_worker(ctx.mode):
        running_children.restart(ctx, rp.WORKER, ctx.clock())
    else:
        logger.info("Restart of the worker asked in %s mode; nothing to restart", ctx.mode)


def _log_dropped(**requests: Optional[str]) -> None:
    for name, target in requests.items():
        if target is not None:
            logger.info("The %s request (%s) was dropped: a stronger request came in the same pass", name, target)


def _handle_requests(ctx: LoopContext, markers: tuple) -> Optional[ld.Decision]:
    """Carry out the tray requests of one pass: quit beats reset beats restarts; both restarts run as the
    two single restarts, never as the Restart-all cascade; a request a stronger one beat is logged."""
    quit_t, reset_t, restart_t, worker_t = markers
    if quit_t is not None:
        _log_dropped(reset=reset_t, restart_manager=restart_t)
        supervision.request_quit(quit_t)
        try:
            _handle_quit(ctx)
        except QuitRequested:
            _log_dropped(restart_worker=worker_t)
            raise
    elif reset_t is not None:
        _log_dropped(restart_manager=restart_t, restart_worker=worker_t)
        reset_setup.reset_running(ctx)
        return ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH)
    elif restart_t is not None:
        nxt = _restart(ctx, restart_t)
        if nxt is not None:
            _log_dropped(restart_worker=worker_t)
            return nxt
    if worker_t is not None:  # also after a Quit Manager that kept the worker
        _restart_worker(ctx)
    return None


def run(ctx: LoopContext) -> ld.Decision:
    """Watch until a reset or a full restart (the next decision) or a quit (raises)."""
    while True:
        running_children.reap(ctx)  # first: a worker that just crashed is about to restart, so it remains
        children_record.prune()  # #610: what was seen to end leaves the record
        _handle_quit(ctx)
        login_control.handle_tray_request(ctx)  # FR-AL-6: after the quit check, outside the restart handling
        nxt = _handle_requests(ctx, ctx.consume_markers())
        if nxt is not None:
            return nxt
        nxt = running_children.step(ctx)
        if nxt is not None:
            return nxt
        supervision.wait_or_quit(POLL_SECONDS)
