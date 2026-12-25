# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``SETUP`` state with the browser page (FR-LN-1, -3, -6; FR-SEC-1).

:func:`enter_setup`:

0. writes the neutral ``STARTING`` (no port) for the tray, and stops the
   broadcaster with its params (no manager runs in setup);
1. writes the setup token: fresh on each entry, or the same one again,
   byte for byte, after a failed first start (FR-LN-6), so the open page
   keeps working;
2. writes or clears ``setup/last_failure``;
3. picks the setup port (``setup_port.choose_setup_port``; the port our
   Caddy already serves counts as free) and stops our Caddy;
4. makes a fresh per-start proxy secret and starts ``run_manager --setup``
   (its stderr in ``logs/setup-start.log``) with it;
5. once setup mode's own Waitress listens (``waitress_ready``), runs Caddy
   on the setup port with the manager's certificate (made when missing):
   Caddy sets the same secret on what it forwards, and never starts before
   the listener is ours (issue #561). Then it prints the URL, the token and
   the certificate's SHA-256 (not before setup mode listens);
6. once its ``/api/health/`` answers through Caddy, writes ``SETUP``
   with the port (and the reason) for the tray and opens the setup page
   (on entering ``SETUP`` only);
7. waits for setup mode to end; the settings file then decides
   (``loop_decisions.decide_after_setup``). A finished setup deletes the
   token file (FR-SEC-1); the loop keeps the token for FR-LN-6.

It returns the next ``Decision``. A quit request raises
``QuitRequested`` (the loop stops everything).

Unattended setup (``--setup-file``) is not a loop state: it runs before
the loop (``launcher.unattended``), which then starts in ``STARTING``
with ``loop_decisions.SETUP_UNATTENDED`` as ``ctx.setup_kind``. A first
start that fails after it comes here with a fresh token
(``loop_decisions.token_after_setup``): no page was open, so there is no
token to keep.
"""
from __future__ import annotations

import logging
import time

from launcher import (browser_launch, caddy_wiring, components, health_probe, setup_port, setup_state, supervision,
                      waitress_ready)
from launcher import loop_decisions as ld
from launcher.loop_context import LoopContext, end_process, local_health_url, quit_aware_wait, wait_for_exit
from shared import proxy_trust, settings_file

logger = logging.getLogger(__name__)

SETUP_PAGE_PATH = "/setup/"
SETUP_HEALTH_TIMEOUT = 120.0  # one budget for setup mode to listen and then to answer
SETUP_STOP_GRACE = 5.0
MIN_HEALTH_SECONDS = 10.0  # the health wait after Caddy started always gets this much


def _token(ctx: LoopContext, policy: str) -> str:
    if policy == ld.TOKEN_SAME and ctx.token:
        setup_state.rewrite_token(ctx.token)
        return ctx.token
    if policy == ld.TOKEN_SAME:  # not expected: only a browser setup asks for the same token
        logger.error("No earlier setup token to keep; writing a fresh one")
    return setup_state.write_fresh_token()


def _last_failure(reason) -> None:
    if reason is None:
        setup_state.clear_last_failure()
    else:
        setup_state.write_last_failure(reason)


def _start_setup_mode(ctx: LoopContext) -> int:
    """Our Caddy stopped, then setup mode started with a fresh secret; return the setup port.

    Caddy comes only once setup mode listens (:func:`_serve`): a program that took the port
    first never gets what Caddy forwards (issue #561).
    """
    port = setup_port.choose_setup_port(held_by_us=caddy_wiring.running_public_port(),
                                        prefer=caddy_wiring.last_public_port())
    caddy_wiring.stop_caddy()
    proxy_trust.new_secret()  # setup mode and Caddy both inherit it
    ctx.setup_proc = components.start_setup_mode(port, ctx.setup_log)
    return port


def _serve(ctx: LoopContext, port: int, deadline: float) -> bool:
    """Caddy on ``port`` once setup mode's own listener is up; ``False`` when it ended or never listened."""
    if not waitress_ready.wait_until_listening(
            caddy_wiring.loopback_ports()[1], ctx.setup_proc, max(deadline - time.monotonic(), 0.0),
            quit_aware_wait):
        return False
    caddy_wiring.start_or_retarget(port, every_address=True)  # never locked out by [server] host (#706)
    return True


def _open_page(ctx: LoopContext, port: int) -> None:
    headless = browser_launch.is_headless()
    if ld.should_open_browser(ld.SETUP, setup_kind=None, headless=headless,
                              no_browser=ctx.no_browser or ctx.print_url):
        browser_launch.open_browser(port, ctx.no_browser, ctx.print_url, SETUP_PAGE_PATH)


def enter_setup(ctx: LoopContext, decision: ld.Decision) -> ld.Decision:
    """Run ``SETUP`` until setup mode ends (module doc); return what comes next."""
    setup_state.write_launcher_state(ld.STARTING)
    supervision.stop_broadcaster(ctx.params_dir)
    token = _token(ctx, decision.token)
    _last_failure(decision.last_failure)
    try:
        port = _start_setup_mode(ctx)
        logger.info("Setup mode started (pid %s) on port %d", ctx.setup_proc.pid, port)
        deadline = time.monotonic() + SETUP_HEALTH_TIMEOUT
        listening = _serve(ctx, port, deadline)
    except health_probe.QuitRequested:
        raise
    except Exception as exc:  # noqa: BLE001 - port, certificate, Caddy or start: one clear failure
        logger.exception("Setup could not start")
        if ctx.setup_proc is not None:
            end_process(ctx.setup_proc, SETUP_STOP_GRACE)
            ctx.setup_proc = None
        return ld.Decision(ld.FAILED, reason=f"Setup could not start: {exc}")
    if listening:
        browser_launch.print_setup_banner(port, SETUP_PAGE_PATH, token)
    if listening and health_probe.wait_for_health(
            local_health_url(port), ctx.setup_proc, timeout=max(deadline - time.monotonic(), MIN_HEALTH_SECONDS)):
        setup_state.write_launcher_state(ld.SETUP, port=port, reason=decision.reason)
        _open_page(ctx, port)
    elif ctx.setup_proc.poll() is None:
        end_process(ctx.setup_proc, SETUP_STOP_GRACE)
        ctx.setup_proc = None
        caddy_wiring.stop_caddy()
        what = "answer" if listening else "listen"
        return ld.Decision(ld.FAILED, reason=f"Setup did not {what} within {SETUP_HEALTH_TIMEOUT:.0f} s")
    code = wait_for_exit(ctx.setup_proc)
    ctx.setup_proc = None
    # Setup mode's Caddy carries its secret: it must not outlive it (issue #561).
    caddy_wiring.stop_caddy()
    logger.info("Setup mode ended with exit code %s", code)
    reason = components.failure_reason(ctx.setup_log, code, "Setup")
    nxt = ld.decide_after_setup(code, settings_file.setup_finished(), reason)
    if nxt.state == ld.STARTING:
        ctx.token = token
        ctx.setup_kind = ld.SETUP_BY_BROWSER
        setup_state.delete_token()
    return nxt
