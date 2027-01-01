# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Bootstrap launcher entry point (FR-LN-1, -5, -7; FR-RS; FR-UA-5, -8; FR-IN-5).

:func:`main` first scrubs the setup secrets out of the environment and
exports the settings location (``child_env.prepare_launcher_environment``,
FR-LN-7), before the tray, Caddy, the browser or any thread; it keeps
the removed ``SETHLANS_SETUP_*`` values for the unattended setup child
alone. Then, by the arguments:

* ``--remove-data [--remove-data-result <file>]``: ``launcher.remove_data``
  (FR-IN-5), then exit.
* ``--setup-file <path> [--setup-only] [--setup-result <file>]``:
  ``launcher.unattended`` takes the single-instance lock and runs setup
  from the answers file before anything else starts (FR-UA-5). With
  ``--setup-only``, or when setup was not saved, the launcher exits with
  its code; otherwise it goes on as below with the lock still held, and
  the loop starts in ``STARTING`` (FR-UA-8).
* otherwise: the single-instance lock of the settings folder, then
  ``--reset-setup`` (``launcher.reset_setup``).

Right after the lock, and before any child starts, the record of an
earlier launcher's children is read (``launcher.leftovers``, #610). While
that launcher still runs, this start is refused like a held lock.
``--reset-setup`` and ``--setup-file`` end what it left before they change
anything; a normal start does so in the loop, with its tray up.

The launcher then starts the tray and the IPC poll thread, and runs
``launcher.machine_loop`` on the main thread. On Linux with no display
there is no tray: one log line says so, a stop signal is
Quit, and Reset is ``--reset-setup`` while stopped. Windows and macOS
always start the tray. There is no splash window:
the tray's menu says "Sethlans is starting...", and the launcher
imports no Qt.
"""

import logging
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

# In frozen mode PyInstaller handles sys.path; only add the launcher
# directory and project root when running from source (issue #177).
if not getattr(sys, "frozen", False):
    launcher_dir = str(Path(__file__).resolve().parent)
    if launcher_dir not in sys.path:
        sys.path.insert(0, launcher_dir)
    project_root = str(Path(__file__).resolve().parent.parent)
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

from launcher import (  # noqa: E402
    browser_launch, cascade, child_env, child_stop, children_record, components, diagnostics, leftovers, login_control,
    machine_loop, quit_state, remove_data, reset_setup, session_end, setup_state, supervision, tray_ipc, unattended,
)
from launcher import loop_decisions as ld  # noqa: E402
from launcher.launcher_args import parse_args  # noqa: E402
from launcher.loop_context import LoopContext  # noqa: E402
from launcher.paths import get_data_dir  # noqa: E402
from launcher.single_instance import LockFileError, acquire_single_instance_lock, release_lock  # noqa: E402
from shared.owner_only_restore import restore_owner_only_dir, restore_settings_file  # noqa: E402
from shared.settings_file import SETUP_SUBDIR  # noqa: E402
from shared.settings_file_io import SettingsPermissionError, ensure_owner_only_dir  # noqa: E402
from shared.version import get_version  # noqa: E402

__version__ = get_version()

_INSTANCE_LOCK = None  # type: ignore[var-annotated]
TRAY_START_CHECK_SECONDS = 3.0
NO_TRAY = ("No display: Sethlans runs without a tray. Stop it with a stop signal (SIGTERM, or Ctrl+C in its "
           "terminal); reset setup with --reset-setup while it is stopped. The setup and worker pages stay "
           "on the LAN.")
ALREADY_RUNNING = ("Sethlans is already running for this account: use its tray, or, where it runs without a "
                   "tray, stop it with a stop signal.")
logger = logging.getLogger(__name__)


def _spawn_tray(secret: str) -> subprocess.Popen:
    """Spawn the tray (the only child given the IPC secret); fail hard if it does not come up."""
    try:
        proc = components.start_tray(secret)
    except Exception as exc:
        print(f"\n[ERROR] Failed to spawn tray helper: {exc}\n"
              "The Sethlans tray is required for the launcher UX.\n"
              "Aborting startup.", file=sys.stderr)
        sys.exit(1)
    try:
        rc = proc.wait(timeout=TRAY_START_CHECK_SECONDS)
    except subprocess.TimeoutExpired:
        return proc  # still alive: healthy
    print(f"\n[ERROR] Tray helper exited immediately with code {rc}.\n"
          "Likely the tray bundle is missing PySide6 or its backend.\n"
          "Aborting startup.", file=sys.stderr)
    sys.exit(1)


def _teardown_tray(tray: Optional[subprocess.Popen]) -> None:
    if tray is None or tray.poll() is not None or quit_state.left_to_windows():
        return
    try:
        tray.terminate()
        ended = child_stop.ended_within(tray, cascade.TRAY_GRACE_SECONDS)
    except OSError:
        ended = False
    if not ended:
        try:
            tray.kill()
        except OSError:
            pass


def _prepare_logs(data_dir: Path) -> None:
    """The settings folder's ``logs`` folder, owner-only; logging configured."""
    ensure_owner_only_dir(data_dir / "logs")
    from launcher.logging_setup import configure as _configure_logging
    _configure_logging("launcher", data_dir=data_dir)
    from shared.default_owner import log_kept_failure
    log_kept_failure()  # #381: the windowed launcher's first report of it went nowhere
    logger.debug("Launcher starting; version=%s pid=%d data_dir=%s", __version__, os.getpid(), data_dir)


def _pre_orchestration_setup(data_dir: Path):
    """Signals, the watch for the end of the Windows session (#690), stale markers, the tray and the
    IPC poll thread; return ``(tray, secret)``.

    The tray's state file is set to ``STARTING`` before the tray starts, so it never
    shows the last run's state (``STOPPING``, or ``RUNNING`` after a crash). With no
    display on Linux there is no tray: ``tray`` is ``None``, which the loop, the
    cascade and the teardown all take; the poll thread still runs the broadcaster.
    """
    supervision.install_signal_handlers()
    session_end.start()
    tray_ipc.sweep_stale_markers(data_dir)
    setup_state.write_launcher_state(ld.STARTING)
    secret = tray_ipc.generate_secret()
    tray = None
    if platform.system() == "Linux" and browser_launch.is_headless():
        logger.warning(NO_TRAY)
    else:
        tray = _spawn_tray(secret)
    supervision.start_ipc_poll_thread(
        data_dir, secret=secret,
        tray_pid_provider=lambda: tray.pid if tray is not None else -1,
    )
    return tray, secret


def _run_orchestration(data_dir: Path, args, tray, secret, setup_kind: Optional[str] = None) -> int:
    """Run the launcher loop (``machine_loop.run_loop``); ``setup_kind``: how a setup just before ended."""
    ctx = LoopContext(
        settings_dir=data_dir, secret=secret, tray=tray,
        no_browser=args.no_browser, print_url=args.print_url, setup_kind=setup_kind,
    )
    return machine_loop.run_loop(ctx)


def _boot(args, data_dir: Path, setup_kind: Optional[str] = None) -> int:
    tray, secret = _pre_orchestration_setup(data_dir)
    try:
        try:
            rc = _run_orchestration(data_dir, args, tray, secret, setup_kind)
        except KeyboardInterrupt:
            print("\nSethlans shutting down...")
            rc = 0
    finally:
        # FR-6: tray teardown reaches every exit path (incl. uncaught).
        _teardown_tray(tray)
    return rc


def _shutdown_supervisors_for_finally() -> None:
    supervision.get_shutdown_event().set()
    supervision.shutdown_supervisors()


def _already_running(args) -> int:
    if args.reset_setup:
        print(reset_setup.REFUSED, file=sys.stderr)
        return 1
    print(ALREADY_RUNNING, file=sys.stderr)
    return 0


def _take_lock() -> Optional[Path]:
    """The settings folder made owner-only and its lock taken (held to the end), then its logs and
    logging, and the record of children opened (#610); ``None`` when another launcher holds the lock
    (no ``logs/`` is made then) or the recorded one still runs."""
    global _INSTANCE_LOCK
    data_dir = get_data_dir()
    ensure_owner_only_dir(data_dir)
    _INSTANCE_LOCK = acquire_single_instance_lock(data_dir)
    if _INSTANCE_LOCK is None:
        return None
    _prepare_logs(data_dir)
    restore_settings_file()  # copied back from a backup, it has only its folder's rights
    for name in (SETUP_SUBDIR, "logs"):  # the same (#939); before the record in setup/ is written anew
        restore_owner_only_dir(data_dir / name)
    record = leftovers.take_over(data_dir)
    if record is None:
        return None
    children_record.bind(record)
    return data_dir


def _take_clear_lock() -> Optional[Path]:
    """:func:`_take_lock` for a command that changes settings: nothing an earlier launcher left may
    still run (``leftovers.StillRunning``)."""
    data_dir = _take_lock()
    if data_dir is not None:
        leftovers.require_closed(children_record.current())
    return data_dir


def _release(lock) -> None:
    children_record.close()  # #610: this launcher leaves the record before the lock is free
    release_lock(lock)


def _unattended(args, setup_env) -> int:
    """``--setup-file``: setup under the lock, then exit or go on into the loop (FR-UA-5, -8)."""
    try:
        outcome = unattended.run(args.setup_file, args.setup_result, setup_env, _take_clear_lock)
    finally:
        setup_env.clear()  # FR-LN-7: the values were for that one child; nothing else gets them
    if outcome.code == unattended.EXIT_SAVED and args.setup_only:
        login_control.apply_after_setup_only()  # FR-AL-3: a failure is a log warning, never the exit code
    if args.setup_only or outcome.code != unattended.EXIT_SAVED:
        return outcome.code
    return _boot(args, get_data_dir(), setup_kind=outcome.setup_kind)


def _dispatch(args, setup_env) -> int:
    if args.setup_file is None:
        setup_env.clear()  # FR-LN-7: no unattended child, so nothing may keep the values
    if args.remove_data:
        return remove_data.run(args.remove_data_result)
    if args.setup_file is not None:
        return _unattended(args, setup_env)
    try:
        data_dir = _take_clear_lock() if args.reset_setup else _take_lock()
    except (LockFileError, SettingsPermissionError, leftovers.StillRunning) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    if data_dir is None:
        return _already_running(args)
    if args.reset_setup:
        reset_setup.reset_from_command_line()
    return _boot(args, data_dir)


def _main(argv, setup_env=None) -> int:
    global _INSTANCE_LOCK
    diagnostics.install_diagnostics()
    started_at = time.monotonic()
    rc = 1
    setup_env = {} if setup_env is None else setup_env
    try:
        args = parse_args(argv, __version__)
        rc = _dispatch(args, setup_env)
        return rc
    finally:
        setup_env.clear()  # FR-LN-7: on every path, also a usage error or a normal start
        diagnostics.finalize_main(
            rc=rc, started_at=started_at,
            shutdown_supervisors=_shutdown_supervisors_for_finally,
            release_lock=_release, instance_lock=_INSTANCE_LOCK,
        )
        _INSTANCE_LOCK = None


def main(argv=None) -> int:
    """Launcher entry (module doc)."""
    removed = child_env.prepare_launcher_environment()  # FR-LN-7: before the tray, Caddy, the browser or any thread
    setup_env = child_env.setup_answers_env(removed)
    removed.clear()  # only the unattended setup child's values are kept, and only until it ran
    return _main(argv, setup_env)


if __name__ == "__main__":
    from shared.default_owner import use_token_user_as_default_owner
    use_token_user_as_default_owner()  # #381: before anything is created or started
    sys.exit(main() or 0)
