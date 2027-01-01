# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Main entry point for the Sethlans Reborn Worker Agent.

Registers with the manager, sends heartbeats, polls for jobs, and
dispatches render threads. Supports graceful shutdown via signals.
"""

import argparse
import logging
import signal
import sys

from sethlans_worker_agent import runtime_state  # noqa: F401  # bind boot_id at agent-module import time (FR-RT-5)
from sethlans_worker_agent.agent_logging import configure_logging
from sethlans_worker_agent import agent_caddy, config, config_store, start_failure
from sethlans_worker_agent import stop_watch
from sethlans_worker_agent.web_ui import port_check, start_server
from shared import launcher_watch
from shared.owner_only_restore import restore_owner_only
from shared.stop_limits import ORPHAN_WORKER_LIMIT_SECONDS

# Logger creation is import-safe; configure_logging runs inside main().
logger = logging.getLogger(__name__)


def _parse_args(argv=None):
    """Parse CLI args. Must be called from main(), never at import time (issue #119)."""
    parser = argparse.ArgumentParser(description="Sethlans Reborn Worker Agent")
    parser.add_argument(
        '--loglevel', dest='loglevel',
        choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
        default='INFO',
        help='Set the logging level for console and file output.'
    )
    return parser.parse_args(argv)


def _front_end_failed():
    """Whether the page's HTTPS front end (Caddy) has failed for good."""
    return agent_caddy.check_caddy_error(agent_shutdown._caddy_supervisor)


def _exit_for_front_end():
    """End the worker because its front end failed: reason, orderly shutdown, exit 1 (a launcher restarts it).

    The shutdown is requested first, so running jobs stop and hand themselves back as in any other stop (#700).
    """
    logger.critical("Caddy supervision failed — worker exiting")
    start_failure.report("The worker's HTTPS front end (Caddy) stopped.")
    agent_shutdown.request_shutdown()
    try:
        _graceful_shutdown()
    except Exception:  # noqa: BLE001 - the main loop would take it, see the shutdown and end with 0 ("asked to stop")
        logger.exception("The shutdown after the front end's failure was not complete.")
    sys.exit(1)


def _run_setup_phase():
    """Handle TLS, web server and Caddy start, then enrollment.

    Returns ``True`` once the worker is enrolled and the main loop should
    proceed, or ``False`` if shutdown was requested first. Exits 4 when
    enrollment with ``SETHLANS_WORKER_ENROLLMENT_KEY`` failed every try.
    Without a token or a key the worker waits for setup (FR-WK-7).
    Exits 1 when another program uses the page's loopback port, or when
    the page's front end fails for good during that wait (#698).
    """
    # Before anything of the page: a port another program holds is a start failure (#610).
    if not port_check.check_or_exit(_shutdown_event):
        return False

    # Copied back from a backup, config.json has only its folder's rights: owner-only again.
    restore_owner_only(config_store.user_config_path())

    # TLS setup — once, before the web server.
    from sethlans_worker_agent import tls_setup
    from shared.cert_utils import CertificateError
    try:
        cert_path, key_path, _fingerprint = tls_setup.setup_certificates()
    except CertificateError as e:
        logger.critical("TLS certificate error: %s", e)
        start_failure.report("The worker's TLS certificate could not be set up.")
        sys.exit(1)

    # Start Waitress first (plaintext loopback upstream), then Caddy
    # in front. Caddy crash-loops harmlessly if Waitress is not yet
    # accepting, but starting Waitress first removes the race.
    start_server(cert_path, key_path)
    supervisor = agent_caddy.build_caddy_supervisor(cert_path, key_path)
    supervisor.start()
    agent_shutdown.set_caddy_supervisor(supervisor)

    # Enrollment (setup-rebuild FR-WK-6, FR-WK-7): a saved token, the
    # SETHLANS_WORKER_ENROLLMENT_KEY path (taken in main), or wait for setup.
    from sethlans_worker_agent import enrollment_start
    # With the page disabled its front end does not matter to the wait; the main loop looks at it as ever.
    code = enrollment_start.wait_until_enrolled(_shutdown_event, _front_end_failed if config.UI_ENABLED else None)
    if code == enrollment_start.SHUTDOWN:
        return False
    if code == enrollment_start.FRONT_END_FAILED:
        _exit_for_front_end()
    if code != enrollment_start.ENROLLED:
        start_failure.report("The worker could not enroll with the manager.")
        sys.exit(code)
    return True


# --- Main Application Logic ---
def main(argv=None):
    """Main loop: parse args, configure logging, register, heartbeat, poll, dispatch, shutdown."""
    args = _parse_args(argv)
    configure_logging(args.loglevel)

    # The page password from SETHLANS_WORKER_UI_PASSWORD[_FILE]: both are
    # removed from os.environ here, before any thread, child process, the
    # worker page or enrollment starts. Exits 5 when the value is unusable.
    from sethlans_worker_agent import ui_password_env
    ui_password_env.apply_or_exit()
    # SETHLANS_WORKER_ENROLLMENT_KEY likewise: removed from os.environ and kept
    # in enrollment_start for wait_until_enrolled, so no child inherits it.
    from sethlans_worker_agent import enrollment_start
    enrollment_start.take_key()
    # The saved Pause (WM-PA-1) is in effect before the worker page starts and before the first poll.
    from sethlans_worker_agent import worker_pause
    worker_pause.restore()

    signal.signal(signal.SIGINT, _shutdown_handler)
    signal.signal(signal.SIGTERM, _shutdown_handler)
    # POSIX: the terminal or session went away. Not when hangups are already
    # ignored (nohup, or a supervisor that asks for it): keep running then (#254).
    if hasattr(signal, 'SIGHUP') and signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:
        signal.signal(signal.SIGHUP, _shutdown_handler)
    # Before anything that can block or start Blender: the launcher's stop file (Windows, #250).
    stop_watch.start(agent_shutdown.request_shutdown, _shutdown_event)
    # Likewise before enrollment: a launcher that ends without stopping the worker (#610).
    launcher_watch.start(agent_shutdown.launcher_gone, ORPHAN_WORKER_LIMIT_SECONDS)

    logger.info("Sethlans Reborn Worker Agent Starting...")

    # Start Windows session unlock monitor (FR-4c).
    from sethlans_worker_agent.idle_detection.session_win32 import (
        start_session_monitor,
    )
    start_session_monitor()

    if not _run_setup_phase():
        _graceful_shutdown()
        return

    # Unreal startup checks (owner lock, cache ACL, first engine detection);
    # a no-op unless SETHLANS_UNREAL_ENABLED (NF-6). Guarded: never raises.
    from sethlans_worker_agent import unreal_bridge
    unreal_bridge.startup()
    # Blender scene cache (SC-WK-1/2): owner lock, recovery and the start-up clean before the
    # first poll; when it cannot be opened, no Blender job is polled and a thread retries. Never raises.
    from sethlans_worker_agent import scene_cache
    scene_cache.startup(stop_event=_shutdown_event)
    # A Blender unpack cut short by a quit leaves a staging folder: removed here, never an installed version (#324).
    from sethlans_worker_agent import blender_install
    blender_install.sweep_staging()
    # Job folders left in the output folder by a killed worker or a failed upload (#552).
    from sethlans_worker_agent import job_output_sweep
    job_output_sweep.sweep_output_dir()

    worker_id = None

    while not _shutdown_event.is_set():
        try:
            if _front_end_failed():
                _exit_for_front_end()
            _prune_finished_threads()
            if not worker_id:
                worker_id = _try_register_worker()
                if not worker_id:
                    _shutdown_event.wait(30)
                    continue
            _run_loop_iteration(worker_id)
        except Exception as e:
            logger.critical(
                f"An unhandled exception occurred in the main loop: {e}",
                exc_info=True
            )
            logger.info("Restarting main loop in 60 seconds...")
            _shutdown_event.wait(60)

    _graceful_shutdown()


# --- Backward-compat re-exports ---
# Tests and external callers may still import these from this module.
from sethlans_worker_agent import agent_shutdown  # noqa: E402
from sethlans_worker_agent.agent_shutdown import (  # noqa: F401, E402
    _shutdown_event,
    _active_threads,
    _active_threads_lock,
    SHUTDOWN_TIMEOUT_SECONDS,
    _prune_finished_threads,
    _shutdown_handler,
    _wait_for_active_threads,
    _graceful_shutdown,
)
from sethlans_worker_agent.agent_loop import (  # noqa: F401, E402
    _should_skip_polling,
    _try_register_worker,
    _run_loop_iteration,
)


if __name__ == '__main__':
    main()
