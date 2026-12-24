# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Caddy supervisor lifecycle (start / stop / watchdog).

See ``shared/caddy_supervisor/__init__.py`` for the public API overview
and supervision semantics. Generic across manager and worker: the
caller supplies a pure-function Caddyfile renderer, a set of template
kwargs, the env-var name used by the external-Caddyfile branch
(Docker), and the mapping used to overlay those kwargs onto Caddy's
spawn env.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Union

from shared import polled_wait
from shared.caddy_supervisor import process as _proc
from shared.caddy_supervisor.checks import (  # noqa: F401 - the errors are re-exported
    CaddyBinaryNotFoundError, CaddyfileNotFoundError, check_external_caddyfile, env_overlay, validate_binary,
)
from shared.caddy_supervisor.io import atomic_write_text

logger = logging.getLogger(__name__)

# Lifecycle constants (mirror manager lifecycle table).
MAX_RESTART_ATTEMPTS = 3
RESTART_BACKOFF_SECONDS = 1.0
STABLE_UPTIME_RESET_SECONDS = 60.0
WATCHDOG_POLL_SECONDS = 0.5
SHUTDOWN_DRAIN_DEFAULT_SECONDS = 10.0


class CaddySupervisor:
    """Supervise a Caddy subprocess.

    Generic across manager and worker. The caller supplies the
    Caddyfile renderer (pure function returning a str) plus template
    kwargs, the env-var name whose presence activates the external
    (Docker) branch, and the mapping from template-kwarg name to env
    var name used to overlay kwargs onto Caddy's spawn env in the
    external branch.
    """

    def __init__(
        self,
        *,
        binary_path: Union[str, Path],
        caddyfile_path: Union[str, Path],
        caddyfile_renderer: Callable[..., str],
        template_kwargs: Mapping[str, object],
        caddyfile_path_env: str,
        env_overlay_mapping: Mapping[str, str],
        extra_env: Optional[Mapping[str, str]] = None,
        on_spawn: Optional[Callable[[subprocess.Popen], None]] = None,
    ) -> None:
        """Construct a supervisor. See module docstring for semantics.

        ``on_spawn`` is told each Caddy process just started, also a restart
        by the watchdog, on the spawning thread and with no lock held.
        """
        self._on_spawn = on_spawn
        self._binary_path = Path(binary_path)
        self._caddyfile_path = Path(caddyfile_path)
        self._caddyfile_renderer = caddyfile_renderer
        self._template_kwargs: Dict[str, object] = dict(template_kwargs)
        self._caddyfile_path_env = caddyfile_path_env
        self._env_overlay_mapping: Dict[str, str] = dict(env_overlay_mapping)
        # Always given to Caddy, in both branches (the worker's per-start
        # proxy secret, issue #561); never written to a file.
        self._extra_env: Dict[str, str] = dict(extra_env or {})
        self._process: Optional[subprocess.Popen] = None
        self._watchdog_thread: Optional[threading.Thread] = None
        self._shutdown_event = threading.Event()
        self._process_lock = threading.Lock()
        # Populated with the env-var overlay passed to Caddy when the
        # external-Caddyfile branch is active; ``None`` means "inherit
        # parent env unchanged" (native-dev / frozen-install).
        self._spawn_env: Optional[dict] = None

        #: Set when supervision has given up (retry budget exhausted).
        #: The caller polls this flag and exits on detection.
        self.error_event = threading.Event()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Template Caddyfile, spawn Caddy, start watchdog thread.

        If ``<caddyfile_path_env>`` is set in ``os.environ``, use the
        pre-baked Caddyfile at that path (Docker). Otherwise render via
        ``caddyfile_renderer`` and atomically write to
        ``caddyfile_path``.

        A :meth:`stop` that comes in before Caddy is spawned wins:
        nothing is spawned and no watchdog starts.
        """
        # One stop event per start: an older watchdog keeps its own, set, one.
        stop_requested = self._shutdown_event = threading.Event()
        validate_binary(self._binary_path)
        self._spawn_env = dict(self._extra_env) or None
        external_path = os.environ.get(self._caddyfile_path_env)
        if external_path:
            external = Path(external_path)
            check_external_caddyfile(external, self._caddyfile_path_env)
            self._caddyfile_path = external
            self._spawn_env = env_overlay(self._env_overlay_mapping, self._template_kwargs, self._extra_env)
            logger.info("Using external Caddyfile at %s (skipping template)", external)
        else:
            content = self._caddyfile_renderer(**self._template_kwargs)
            atomic_write_text(self._caddyfile_path, content)
            logger.info("Caddyfile written to %s", self._caddyfile_path)
        if not self._spawn_locked(stop_requested):
            logger.info("Stop requested; Caddy not started")
            return

        watchdog = threading.Thread(
            target=self._watchdog_loop,
            args=(stop_requested,),
            name="caddy-supervisor-watchdog",
            daemon=True,
        )
        watchdog.start()
        self._watchdog_thread = watchdog

    def stop(self, timeout: float = SHUTDOWN_DRAIN_DEFAULT_SECONDS,
             not_after: Optional[polled_wait.NotAfter] = None) -> None:
        """Stop Caddy gracefully; escalate to kill on timeout.

        Waits for a spawn in progress and stops what it started; none
        follows, even if the watchdog join times out. ``not_after`` can
        cut every wait short while it runs (``shared.polled_wait``).
        """
        self._shutdown_event.set()
        with self._process_lock:
            proc = self._process
        if proc is not None and proc.poll() is None:
            self._stop_process(proc, timeout, not_after)
        if self._watchdog_thread is not None:
            started = time.monotonic()
            if not polled_wait.thread_ended(self._watchdog_thread, 5.0, not_after):
                logger.warning(
                    "Caddy watchdog thread did not terminate within %.1fs",
                    time.monotonic() - started,
                )

    @staticmethod
    def _stop_process(proc: subprocess.Popen, timeout: float,
                      not_after: Optional[polled_wait.NotAfter]) -> None:
        """Ask a running Caddy to stop, and kill it when it does not in time."""
        _proc.signal_graceful_stop(proc)
        started = time.monotonic()
        if polled_wait.process_ended(proc, timeout, not_after):
            return
        logger.warning(
            "Caddy did not exit within %.1fs; escalating to kill",
            time.monotonic() - started,
        )
        _proc.force_kill(proc)
        if not polled_wait.process_ended(proc, 5.0, not_after):
            logger.error("Caddy did not exit after kill escalation")

    def is_running(self) -> bool:
        """Return True if Caddy's process appears to be live."""
        with self._process_lock:
            proc = self._process
        return proc is not None and proc.poll() is None

    def update_template_kwargs(self, **new_kwargs) -> None:
        """Update template kwargs; call :meth:`restart` to apply."""
        self._template_kwargs.update(new_kwargs)

    def restart(self, timeout: float = SHUTDOWN_DRAIN_DEFAULT_SECONDS) -> None:
        """Stop Caddy and restart with a freshly rendered Caddyfile."""
        self.stop(timeout=timeout)
        self.error_event.clear()
        self.start()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _spawn_locked(self, stop_requested: threading.Event) -> bool:
        """Spawn Caddy unless a stop has begun (same lock as stop()'s read)."""
        with self._process_lock:
            if stop_requested.is_set():
                return False
            proc = self._process = _proc.spawn(
                self._binary_path, self._caddyfile_path, env=self._spawn_env,
            )
        self._notify_spawn(proc)
        return True

    def _notify_spawn(self, proc: subprocess.Popen) -> None:
        """Tell ``on_spawn``; its failure never touches the supervision."""
        if self._on_spawn is None:
            return
        try:
            self._on_spawn(proc)
        except Exception:  # noqa: BLE001
            logger.exception("The Caddy spawn callback failed")

    def _watchdog_loop(self, stop_requested: threading.Event) -> None:
        """Poll Caddy and restart on crash within the retry budget."""
        last_spawn_monotonic = time.monotonic()
        restart_attempts = 0
        while not stop_requested.is_set():
            if stop_requested.wait(WATCHDOG_POLL_SECONDS):
                return
            with self._process_lock:
                proc = self._process
            if proc is None:
                continue
            exit_code = proc.poll()
            if exit_code is None:
                restart_attempts = self._maybe_reset_counter(
                    restart_attempts, last_spawn_monotonic,
                )
                continue
            if stop_requested.is_set():
                return
            last_spawn_monotonic, restart_attempts, stop = (
                self._handle_crash(exit_code, restart_attempts, stop_requested)
            )
            if stop:
                return

    def _maybe_reset_counter(
        self, restart_attempts: int, last_spawn_monotonic: float,
    ) -> int:
        """Reset the restart counter if Caddy has been stable long enough."""
        if restart_attempts <= 0:
            return restart_attempts
        uptime = time.monotonic() - last_spawn_monotonic
        if uptime < STABLE_UPTIME_RESET_SECONDS:
            return restart_attempts
        logger.info(
            "Caddy stable for %.0fs; resetting restart counter", uptime,
        )
        return 0

    def _handle_crash(
        self, exit_code: int, restart_attempts: int,
        stop_requested: threading.Event,
    ) -> tuple[float, int, bool]:
        """Process a detected Caddy exit; return (last_spawn_ts, attempts, stop)."""
        logger.warning(
            "Caddy exited with code %s (attempt %d/%d)",
            exit_code, restart_attempts + 1, MAX_RESTART_ATTEMPTS,
        )
        restart_attempts += 1
        if restart_attempts > MAX_RESTART_ATTEMPTS:
            logger.error(
                "Caddy restart budget exhausted after %d attempts; "
                "signalling supervision error",
                MAX_RESTART_ATTEMPTS,
            )
            self.error_event.set()
            return (time.monotonic(), restart_attempts, True)
        if stop_requested.wait(RESTART_BACKOFF_SECONDS):
            return (time.monotonic(), restart_attempts, True)
        try:
            if not self._spawn_locked(stop_requested):
                return (time.monotonic(), restart_attempts, True)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Failed to restart Caddy: %s", exc)
            self.error_event.set()
            return (time.monotonic(), restart_attempts, True)
        return (time.monotonic(), restart_attempts, False)
