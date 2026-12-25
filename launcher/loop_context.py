# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the launcher loop knows and holds (FR-LN-1), and its small waits.

:class:`LoopContext` is built once by ``run_launcher`` and passed to
every state of the loop (``machine_loop``, ``setup_step``, ``starting``,
``running``, ``reset_setup``). Its live fields (the children, the token
kept for FR-LN-6, how the setup before ended) are read and written by
the loop thread only.

A quit request (the tray's Quit or a signal, ``launcher.supervision``)
raises ``health_probe.QuitRequested`` out of every wait here, and
``machine_loop`` turns it into ``STOPPING``.
"""
from __future__ import annotations

import datetime as _dt
import logging
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from launcher import child_stop, supervision, tray_ipc
from launcher.component_state import Components
from launcher.components import MANAGER_START_LOG, SETUP_START_LOG, WORKER_START_LOG
from launcher.health_probe import QuitRequested
from launcher.login_start.result import Result
from shared.loopback_port import worker_page_port

logger = logging.getLogger(__name__)

EXIT_POLL_SECONDS = 0.25


def local_health_url(port: int) -> str:
    """``/api/health/`` on this machine's ``port`` (loopback, through Caddy)."""
    return f"https://127.0.0.1:{int(port)}/api/health/"


def worker_health_port() -> int:
    """The worker page's port, from the worker's own sources (environment, its config files, else 8081).

    The launcher's children get its environment, so it reads the same
    variables and files the worker does, through the reader the tray uses too
    (``shared.loopback_port``, issues #356, #697). A variable that is not a
    port number is an error, never a silent default.
    """
    return worker_page_port()


@dataclass
class LoopContext:
    """The loop's inputs and live state (see the module doc)."""

    settings_dir: Path
    secret: str = field(repr=False)
    tray: Optional[subprocess.Popen] = None
    tray_pid_override: Optional[int] = None  # tests: markers written by the test process
    params_dir: Optional[Path] = None  # broadcaster_params.json (default: the manager's folder)
    no_browser: bool = False
    print_url: bool = False
    manager: Optional[subprocess.Popen] = None
    worker: Optional[subprocess.Popen] = None
    setup_proc: Optional[subprocess.Popen] = None
    token: Optional[str] = field(default=None, repr=False)  # the token of the setup before (FR-LN-6)
    setup_kind: Optional[str] = None  # how the setup before ended; None on a normal start
    mode: Optional[str] = None
    port: Optional[int] = None  # the manager's public port while it runs
    markers_since: Optional[_dt.datetime] = None  # reset/restart older than this are dropped
    worker_start_exit: Optional[int] = None  # exit code of a worker that ended while starting (FR-CR-4)
    states: Components = field(default_factory=Components)  # one state per running component (FR-CR-2)
    login_result: Optional[Result] = None  # the latest Start at login outcome (FR-AL-3, FR-AL-6)
    login_enabled: Optional[bool] = None  # the setting it was applied for
    clock: Callable[[], float] = time.monotonic  # injectable, so no test sleeps (FR-CR-5)

    def __post_init__(self) -> None:
        self.settings_dir = Path(self.settings_dir)
        if self.params_dir is None:
            from launcher.broadcaster_supervisor import broadcaster_params_dir
            self.params_dir = broadcaster_params_dir()

    @property
    def tray_pid(self) -> int:
        if self.tray_pid_override is not None:
            return self.tray_pid_override
        return self.tray.pid if self.tray is not None else -1

    @property
    def manager_log(self) -> Path:
        return self.settings_dir / "logs" / MANAGER_START_LOG

    @property
    def worker_log(self) -> Path:
        return self.settings_dir / "logs" / WORKER_START_LOG

    @property
    def setup_log(self) -> Path:
        return self.settings_dir / "logs" / SETUP_START_LOG

    def accept_markers_from_now(self) -> None:
        """Drop reset and restart requests made before now (security review L5)."""
        self.markers_since = _dt.datetime.now(_dt.timezone.utc)

    def consume_markers(self) -> tuple:
        """``(quit, reset, restart, restart_worker)`` targets from the tray's markers."""
        return tray_ipc.consume_all_markers(self.settings_dir, self.secret, self.tray_pid, self.markers_since)

    def second_quit_check(self) -> bool:
        """A second Quit during a cascade (FR-21); it also stands as a quit request.

        With no quit pending there is no first click, so nothing is read.
        """
        if supervision.quit_target() is None:
            return False
        target = tray_ipc.consume_quit_marker(self.settings_dir, self.secret, self.tray_pid)
        if target is None:
            return False
        supervision.request_quit(supervision.QUIT_ALL)
        return True


def raise_if_quit() -> None:
    """Raise ``QuitRequested`` when any quit is pending."""
    if supervision.quit_target() is not None:
        raise QuitRequested()


def quit_aware_wait(seconds: float) -> bool:
    """Pause; a quit asked for meanwhile raises ``QuitRequested``."""
    if supervision.wait_or_quit(seconds):
        raise QuitRequested()
    return False


def wait_for_exit(proc: subprocess.Popen, poll: float = EXIT_POLL_SECONDS) -> int:
    """Wait for ``proc`` to end and return its exit code; raise on a quit request."""
    while True:
        try:
            return proc.wait(timeout=poll)
        except subprocess.TimeoutExpired:
            raise_if_quit()


def end_process(proc: Optional[subprocess.Popen], grace: float) -> Optional[int]:
    """Stop ``proc`` if it still runs (ask, then kill: ``child_stop``); its exit code, or
    ``None`` when it would not end. The waits are shorter while Windows ends the session (#690)."""
    if proc is None:
        return None
    if proc.poll() is None:
        try:
            try:
                child_stop.request_stop(proc)
                patience = grace
            except OSError as exc:  # it was never asked: no grace to wait out
                logger.warning("The stop request to pid %s failed, killing it: %s", proc.pid, exc)
                patience = 0
            if not child_stop.ended_within(proc, patience) and not child_stop.leave_running(proc):
                child_stop.kill(proc)
                if not child_stop.ended_within(proc, grace):
                    logger.error("pid %s did not end after kill", proc.pid)
        except OSError as exc:
            logger.warning("Could not stop pid %s: %s", proc.pid, exc)
    return proc.poll()
