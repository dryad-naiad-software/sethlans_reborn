# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``STARTING`` state and the entry into ``RUNNING`` (FR-LN-1, -2, -6).

:func:`start_mode` starts what the finished mode runs:

* ``manager`` and ``manager_worker``: Caddy stops, then the manager starts, its
  stderr in ``logs/manager-start.log``; Caddy starts on ``[server] port`` only
  once the manager's own process tree holds the listener on its public app port
  (``launcher.waitress_ready``, issue #420; nothing is sent to the port). Its ``/api/health/`` through
  Caddy is waited for up to :data:`HEALTH_TIMEOUT` while it lives. In
  ``manager_worker`` the worker starts only once the manager answers (it
  needs the local worker's token the manager writes, FR-FS-3).
* No manager starts while another program uses one of its loopback ports
  (``launcher.manager_ports``, #610). A worker counts as started only when its
  page answers and its own process tree listens on loopback.
* ``worker``: Caddy stops and only the worker starts.

A manager that ends, or does not answer in time (it is then stopped), is
decided by ``loop_decisions.decide_after_manager_exit`` with the reason
``components.failure_reason`` reads. In ``worker`` mode the worker is
decided the same way (``decide_after_worker_exit``); in ``manager_worker``
its end is reported in ``RUNNING`` and the manager runs on.

The broadcaster stops (its params deleted) before a manager starts and
when one fails, so it never advertises a manager that is not running;
the new manager writes its params again.

A new manager starts only after the earlier one has ended: on Windows
``manager-start.log`` cannot be replaced while a process holds it, and
that ``PermissionError`` is a clear start failure, never a hang. The same
holds for ``worker-start.log`` and the worker. A start log whose folder
cannot be made private (``SettingsPermissionError``) is its own, generic
failure text.

:func:`enter_running` clears ``last_failure``, writes the state and
opens the browser only after an unattended setup (FR-LN-2);
with ``--print-url`` it prints the address instead. It also resets every
component state (FR-CR-2): what runs now is ``ALIVE``, a component that did
not start is classified like any other stop (retried after the back-off unless its
exit code says a restart cannot help), nothing else is pending.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

from launcher import (browser_launch, caddy_wiring, cascade, components, health_probe, login_control, manager_ports,
                      setup_state, supervision, waitress_ready, web_shutdown)
from launcher import loop_decisions as ld
from launcher.loop_context import LoopContext, end_process, local_health_url, quit_aware_wait, worker_health_port
from shared import port_wait, proxy_trust, public_host
from shared.manager_exit_codes import EXIT_SHUT_DOWN
from shared.settings_file_io import SettingsPermissionError
from shared.topology import has_manager, has_worker

logger = logging.getLogger(__name__)

HEALTH_TIMEOUT = 180.0
MIN_HEALTH_SECONDS = 10.0  # the health wait after Caddy started always gets this much
DASHBOARD_PATH = "/"


def _not_answering(program: str) -> str:
    return f"{program} did not answer within {HEALTH_TIMEOUT:.0f} s"


def _launch_manager(ctx: LoopContext) -> Optional[str]:
    """The manager, with Caddy stopped; the reason when it could not start, else ``None``."""
    try:
        ctx.port = caddy_wiring.configured_public_port()
        # Caddy starts only once this manager's own Waitress listens (issue #420): a program that
        # took the port first never gets what Caddy forwards. So it is down until then.
        caddy_wiring.stop_caddy()
        # A fresh secret for this manager (issue #561): setup mode's Caddy is stopped just above, so
        # nothing that held the setup secret can reach the manager. Caddy comes back after the manager
        # listens and inherits this one; a later manager restart keeps it, and so does Caddy's.
        proxy_trust.new_secret()
        supervision.stop_broadcaster(ctx.params_dir)  # the new manager writes its params again
        # A [server] host Caddy could not use fails here (#706); it can take 30 s, so only after the stops above.
        public_host.wait_for_address(ctx.clock, quit_aware_wait)
        # No manager while another program has one of its ports (#610); Quit works during the wait.
        taken = port_wait.wait_until_free(manager_ports.ports(), ctx.clock, quit_aware_wait)
        if taken is not None:
            return manager_ports.taken_reason(taken)
        ctx.manager = components.start_manager(ctx.manager_log)
    except health_probe.QuitRequested:
        raise
    except SettingsPermissionError as exc:
        logger.error("Could not make %s private: %s", ctx.manager_log, exc)
        return "The manager could not start: its start log could not be made private."
    except PermissionError as exc:
        logger.error("Could not replace %s: %s", ctx.manager_log, exc)
        return (f"The manager could not start: {ctx.manager_log.name} could not be replaced "
                "(an earlier manager may still hold it)")
    except Exception as exc:  # noqa: BLE001 - certificate, Caddy or start: one clear failure
        logger.exception("The manager could not start")
        return f"The manager could not start: {exc}"
    logger.info("Manager started (pid %s); waiting for it on port %d", ctx.manager.pid, ctx.port)
    return None


def _serve_manager(ctx: LoopContext, deadline: float) -> bool:
    """Caddy once the manager itself listens (issue #420); ``False`` when it ended or never did."""
    if not waitress_ready.wait_until_listening(
            caddy_wiring.loopback_ports()[1], ctx.manager, max(deadline - time.monotonic(), 0.0), quit_aware_wait):
        return False
    caddy_wiring.start_or_retarget(ctx.port)
    return True


def _start_manager(ctx: LoopContext) -> Optional[ld.Decision]:
    """``None`` once the manager answers, else the decision for its failure."""
    reason = _launch_manager(ctx)
    code = -1
    if reason is None:
        deadline = time.monotonic() + HEALTH_TIMEOUT  # one budget for the listener and the health wait
        try:
            serving = _serve_manager(ctx, deadline)
        except health_probe.QuitRequested:
            raise
        except Exception as exc:  # noqa: BLE001 - Caddy did not start: the manager is stopped below
            logger.exception("Caddy could not start")
            serving, reason = False, f"The manager could not start: {exc}"
        if serving and health_probe.wait_for_health(
                local_health_url(ctx.port), ctx.manager, timeout=max(deadline - time.monotonic(), MIN_HEALTH_SECONDS)):
            return None
        exited = ctx.manager.poll() is not None
        ended = end_process(ctx.manager, cascade.MANAGER_GRACE_SECONDS)
        code = ended if exited else -1
        if code == EXIT_SHUT_DOWN:
            web_shutdown.manager_ended()  # #887
            raise health_probe.QuitRequested()
        reason = reason or (components.failure_reason(ctx.manager_log, code) if exited
                            else _not_answering("The manager"))
    ctx.manager = None
    supervision.stop_broadcaster(ctx.params_dir)
    logger.warning("The manager did not start: %s", reason)
    return ld.decide_after_manager_exit(code, setup_kind=ctx.setup_kind, reason=reason)


def _start_worker(ctx: LoopContext) -> Optional[str]:
    """The worker; ``None`` once its page answers, else why it did not start."""
    ctx.worker_start_exit = None
    try:
        url = local_health_url(worker_health_port())
        ctx.worker = components.start_worker(ctx.worker_log)
    except SettingsPermissionError as exc:
        logger.error("Could not make %s private: %s", ctx.worker_log, exc)
        return "The worker could not start: its start log could not be made private."
    except PermissionError as exc:
        logger.error("Could not replace %s: %s", ctx.worker_log, exc)
        return (f"The worker could not start: {ctx.worker_log.name} could not be replaced "
                "(an earlier worker may still hold it)")
    except Exception as exc:  # noqa: BLE001
        logger.exception("The worker could not start")
        return f"The worker could not start: {exc}"
    logger.info("Worker started (pid %s)", ctx.worker.pid)
    # The page must answer and the worker itself must listen: another program's page is not it (#610).
    pid = ctx.worker.pid
    if health_probe.wait_for_health(url, ctx.worker, timeout=HEALTH_TIMEOUT,
                                    ready=lambda: waitress_ready.listener_is_ours(pid)):
        return None
    exited = ctx.worker.poll() is not None
    code = end_process(ctx.worker, cascade.WORKER_GRACE_SECONDS)
    ctx.worker = None
    ctx.worker_start_exit = code if exited else None
    return (components.failure_reason(ctx.worker_log, code, "The worker") if exited
            else _not_answering("The worker"))


def start_mode(ctx: LoopContext, mode: str) -> ld.Decision:
    """Run ``STARTING`` for ``mode``; return ``RUNNING`` or the failure decision."""
    ctx.mode = mode
    login_control.apply_setting(ctx)  # FR-AL-3: every start of a finished setup, before STARTING
    setup_state.write_launcher_state(ld.STARTING)
    setup_state.delete_token()  # setup is closed now; the loop keeps the token for FR-LN-6
    if has_manager(mode):
        failed = _start_manager(ctx)
        if failed is not None:
            return failed
    else:
        caddy_wiring.stop_caddy()
        ctx.port = None
    note = None
    if has_worker(mode):
        note = _start_worker(ctx)
        if note is not None:
            logger.warning("The worker did not start: %s", note)
            if not has_manager(mode):
                return ld.decide_after_worker_exit(setup_kind=ctx.setup_kind, reason=note)
    return ld.Decision(ld.RUNNING, mode=mode, reason=note)


def _show_dashboard(ctx: LoopContext) -> None:
    """``--print-url`` prints the address; else the browser opens per FR-LN-2."""
    if ctx.print_url:
        print(f"Sethlans is running at: https://localhost:{ctx.port}{DASHBOARD_PATH}")
    elif ld.should_open_browser(ld.RUNNING, setup_kind=ctx.setup_kind,
                                headless=browser_launch.is_headless(), no_browser=ctx.no_browser):
        browser_launch.open_browser(ctx.port, ctx.no_browser, ctx.print_url, DASHBOARD_PATH)


def enter_running(ctx: LoopContext, note: Optional[str] = None) -> None:
    """``RUNNING`` reached (module doc); ``note`` is a worker that did not start."""
    setup_state.clear_last_failure()
    ctx.states.reset(ctx.mode, manager_up=ctx.manager is not None, worker_up=ctx.worker is not None, note=note,
                     worker_exit=ctx.worker_start_exit, now=ctx.clock())
    ctx.worker_start_exit = None
    ctx.accept_markers_from_now()  # before the tray can see RUNNING and offer Reset
    setup_state.write_launcher_state(ld.RUNNING, port=ctx.port, reason=note)
    logger.info("Sethlans is running (%s)", ctx.mode)
    if ctx.port is not None:
        _show_dashboard(ctx)
    ctx.setup_kind = None
    ctx.token = None
