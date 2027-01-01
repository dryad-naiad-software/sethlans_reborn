# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher's one loop (FR-LN-1): ``SETUP``, ``STARTING``, ``RUNNING``,
``STOPPING``, and the tray failure state ``FAILED``.

:func:`run_loop` starts in ``SETUP`` (fresh token) when setup is not
finished (``settings_file.setup_status``), else in ``STARTING`` for the
finished mode. A settings file that exists but cannot be used starts neither:
``FAILED`` says why (#928). Each state returns the next ``loop_decisions.Decision``:

* ``SETUP``: the setup step (``setup_step.enter_setup``, the browser page;
  ``setup`` is a seam for tests). Unattended setup is no loop state: it
  runs before the loop (``launcher.unattended``), and the caller sets
  ``ctx.setup_kind`` so its first start counts as right after a setup;
* ``STARTING``: ``starting.start_mode``;
* ``RUNNING``: ``starting.enter_running``, then ``running.run``;
* ``FAILED``: Caddy stops, so nothing is open on the LAN;
  the tray shows the reason with View Logs, Restart and Quit; nothing is
  retried on its own. Quit, a Reset or a Restart from the tray leaves it
  (a Restart of any target starts the whole mode again, FR-CR-8). The one
  exception: with the data folder missing it goes on by itself once the
  folder is there (``data_folder_wait``, #928).

A quit request (tray or signal) at any point raises ``QuitRequested``;
the loop then stops everything in ``STOPPING``: the worker, the manager
or setup mode, and the tray, in that order (FR-21; a second Quit kills
at once), then Caddy, and deletes the token file. At the end of the
Windows session (``launcher.session_end``, #690) the worker is asked to
stop before anything else, and all of it keeps to the session's time.

An unexpected error raised from ``SETUP``, ``STARTING`` or ``RUNNING``
(:data:`GUARDED_STATES`) is logged with its traceback in
``launcher.log``; the worker and the manager or setup mode stop (the
tray stays), and the loop goes to ``FAILED`` with the fixed reason
:func:`unexpected_reason`, which holds no text of the error (FR-LN-6:
the tray's reason is owner-only, and nothing of it reaches
``last_failure`` or the setup page's health). Nothing is retried. An
error in ``FAILED`` itself, or an unknown state, is raised to the
caller after ``STOPPING``, so the loop never goes round on its own
failure.

``setup/launcher_state.json`` is written on each state entry for the
tray (6c).

Before the first state, what an earlier launcher left running is waited
for and ended (``launcher.leftovers``, #610); the tray shows that, and
Quit works meanwhile. What cannot be ended makes this start ``FAILED``,
and a Restart or Reset from there tries to end it again first.
"""
from __future__ import annotations

import logging
import sys
from typing import Callable, Optional

from launcher import (
    caddy_wiring, cascade, children_record, data_folder_wait, leftovers, login_control, quit_state, reset_setup, running,
    running_children, setup_state, setup_step, starting, supervision,
)
from launcher import loop_decisions as ld
from launcher.health_probe import QuitRequested
from launcher.loop_context import LoopContext, quit_aware_wait, raise_if_quit
from shared import settings_file

logger = logging.getLogger(__name__)

FAILED_POLL_SECONDS = 0.5
SetupStep = Callable[[LoopContext, ld.Decision], ld.Decision]
GUARDED_STATES = {ld.SETUP: "during setup", ld.STARTING: "while starting", ld.RUNNING: "while running"}


def unexpected_reason(state: str) -> str:
    """The tray's fixed reason for an unexpected error in ``state`` (no error text)."""
    return (f"An unexpected error stopped Sethlans {GUARDED_STATES[state]}. "
            "Open View Logs for details.")


def initial_decision() -> ld.Decision:
    """``SETUP`` with a fresh token when setup is not finished, else ``STARTING``
    (a token file left by an earlier run is deleted then), or ``FAILED`` with why the
    settings file cannot be used (#928)."""
    mode, problem = settings_file.setup_status()
    if problem is not None:
        return ld.Decision(ld.FAILED, reason=problem)
    if mode is None:
        return ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH)
    setup_state.delete_token()
    return ld.Decision(ld.STARTING, mode=mode)


def _show_closing() -> None:
    logger.info(leftovers.WAITING)
    try:
        setup_state.write_launcher_state(ld.STARTING, reason=leftovers.WAITING)
    except OSError as exc:
        logger.warning("Could not write the launcher state: %s", exc)


def close_leftovers() -> Optional[str]:
    """End what an earlier launcher left running (#610); why this start cannot go on, else ``None``."""
    left = leftovers.close_earlier(children_record.current(), wait=quit_aware_wait, on_waiting=_show_closing)
    return leftovers.blocked_reason(left) if left else None


def _first_decision(ctx: LoopContext) -> ld.Decision:
    supervision.stop_broadcaster(ctx.params_dir)
    reason = close_leftovers()
    return initial_decision() if reason is None else ld.Decision(ld.FAILED, reason=reason)


def _retry_leftovers(restart: bool) -> Optional[ld.Decision]:
    """In ``FAILED`` with something still running: try again before anything else (#610).
    ``None`` when nothing of an earlier launcher is in the way, or a Reset may now go on."""
    record = children_record.current()
    if record is None or not record.blocked:
        return None
    reason = close_leftovers()
    if reason is not None:
        return ld.Decision(ld.FAILED, reason=reason)
    return initial_decision() if restart else None


def _close_setup(ctx: LoopContext) -> None:
    setup_state.delete_token()
    ctx.token = None
    ctx.setup_kind = None


def _restart_all(ctx: LoopContext, settings_problem: Optional[str]) -> Optional[ld.Decision]:
    """``STARTING`` again in the finished mode, with nothing left running; ``None`` without a mode.

    With a ``settings_problem`` on entering ``FAILED`` the file is looked at as at a start (#928): still
    unusable is ``FAILED`` again, and a file moved away since opens setup, as its reason says."""
    mode, problem = settings_file.setup_status()  # not ctx.mode: stale after a Reset and a failed setup
    if mode is None and (problem or settings_problem):
        return initial_decision()
    if mode is None:
        logger.info("Restart asked in %s, but setup is not finished; nothing to start", ld.FAILED)
        return None
    return running_children.restart_all(ctx, mode)


def _tray_request(ctx: LoopContext, settings_problem: Optional[str]) -> Optional[ld.Decision]:
    """Carry out the tray's request in ``FAILED``; ``None`` to stay there. Quit raises."""
    action = ld.ipc_precedence(*ctx.consume_markers())
    if action is None:
        return None
    if action[0] == ld.IPC_QUIT:
        raise QuitRequested()
    reset = action[0] == ld.IPC_RESET
    retried = _retry_leftovers(restart=not reset)
    if retried is not None:
        return retried
    if reset:
        return reset_setup.reset_and_decide(ctx)
    return _restart_all(ctx, settings_problem)  # a restart of any target is a restart of all (FR-CR-8)


def failed(ctx: LoopContext, reason: str) -> ld.Decision:
    """``FAILED``: wait for Quit (raises), a tray Reset (``SETUP``) or a tray Restart (``STARTING``), or for a
    missing data folder to come back (``STARTING``, #928)."""
    folder = data_folder_wait.begin(ctx, reason)
    if folder is not None:
        reason = f"{reason} {data_folder_wait.GOES_ON}"
    caddy_wiring.stop_caddy()
    supervision.stop_broadcaster(ctx.params_dir)
    ctx.port = None
    _close_setup(ctx)
    ctx.accept_markers_from_now()  # before the tray can see FAILED
    setup_state.write_launcher_state(ld.FAILED, reason=reason)
    logger.error("Sethlans stopped on an error: %s", reason)
    print(f"[ERROR] Sethlans stopped on an error: {reason}", file=sys.stderr)
    settings_problem = settings_file.setup_status()[1]
    while True:
        raise_if_quit()
        login_control.handle_tray_request(ctx)  # FR-AL-6
        nxt = _tray_request(ctx, settings_problem)
        if nxt is None and folder is not None and folder.is_there():
            if settings_file.setup_status()[0] is None:
                folder.look_again()  # the file is being corrected right now
            else:
                logger.info("The data folder is there; Sethlans goes on")
                nxt = _restart_all(ctx, settings_problem)
        if nxt is not None:
            return nxt
        supervision.wait_or_quit(FAILED_POLL_SECONDS)


def _step(ctx: LoopContext, decision: ld.Decision, setup: SetupStep) -> ld.Decision:
    logger.info("Launcher state: %s", decision.state)
    if decision.state == ld.SETUP:
        return setup(ctx, decision)
    if decision.state == ld.STARTING:
        return starting.start_mode(ctx, decision.mode)
    if decision.state == ld.RUNNING:
        starting.enter_running(ctx, decision.reason)
        return running.run(ctx)
    if decision.state == ld.FAILED:
        return failed(ctx, decision.reason or "Unknown failure")
    raise ValueError(f"Unknown launcher state {decision.state!r}")


def _unexpected(ctx: LoopContext, state: str) -> ld.Decision:
    """Called inside ``except``: log the traceback, stop the broadcaster (so the LAN is
    not told about a manager that is stopping) and then the children, go to ``FAILED``."""
    logger.exception("Unexpected error in the %s state; Sethlans goes to %s", state, ld.FAILED)
    supervision.stop_broadcaster(ctx.params_dir)
    cascade.cascade_quit(ctx.worker, ctx.manager or ctx.setup_proc, None,
                         second_quit_check=ctx.second_quit_check)
    ctx.worker = ctx.manager = ctx.setup_proc = None
    return ld.Decision(ld.FAILED, reason=unexpected_reason(state))


def stop_all(ctx: LoopContext) -> None:
    """``STOPPING`` (module doc); every step is attempted."""
    session_ending = quit_state.session_ending()
    if session_ending:  # #690: before the state, whose write can take a second
        cascade.ask(ctx.worker, "worker")
    try:
        setup_state.write_launcher_state(ld.STOPPING)
    except OSError as exc:
        logger.warning("Could not write the launcher state: %s", exc)
    # #690: a tray Quit the loop had not read yet when the session ended is no second Quit, which kills at once
    second_quit_check = None if session_ending else ctx.second_quit_check
    cascade.cascade_quit(ctx.worker, ctx.manager or ctx.setup_proc, ctx.tray,
                         second_quit_check=second_quit_check, worker_asked=session_ending)
    ctx.worker = ctx.manager = ctx.setup_proc = None
    caddy_wiring.stop_caddy()
    supervision.stop_broadcaster(ctx.params_dir)
    try:
        _close_setup(ctx)
    except OSError as exc:
        logger.warning("Could not delete the setup token: %s", exc)


def run_loop(ctx: LoopContext, setup: SetupStep = setup_step.enter_setup) -> int:
    """Run the loop until a quit; 0 then. Errors outside :data:`GUARDED_STATES`
    are raised after ``STOPPING`` (module doc)."""
    setup_state.bind_login_source(lambda: login_control.state_fields(ctx))  # FR-AL-6: every state write
    try:
        decision = _first_decision(ctx)
        while True:
            raise_if_quit()
            try:
                decision = _step(ctx, decision, setup)
            except QuitRequested:
                raise
            except Exception:
                if decision.state not in GUARDED_STATES:
                    raise
                decision = _unexpected(ctx, decision.state)
    except QuitRequested:
        if quit_state.session_ending():
            logger.info("Windows is ending the session; stopping")
        elif supervision.was_signalled():
            logger.info("Signal received; stopping")
        else:
            logger.info("Quit requested; stopping")
    finally:
        try:
            stop_all(ctx)
        finally:
            setup_state.bind_login_source(None)
    return 0
