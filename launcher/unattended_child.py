# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The unattended setup child, ``run_manager --setup --answers <file>``, from start to result (FR-UA-5).

:func:`run_child` starts it (``components.start_unattended_setup``: the
``SETHLANS_SETUP_*`` values, stdout piped, stderr in
``logs/unattended-start.log``) and waits for it in short slices, so the
pipe is always drained and a stop request is seen at once.

Stop requests: for the whole of that window (from before the start to
the result) SIGINT, SIGTERM and, on Windows, SIGBREAK only set a flag
(:class:`StopRequests`), so neither a first nor a second Ctrl+C escapes
as ``KeyboardInterrupt`` without a result. A stop request, or no end
within :data:`RUN_TIMEOUT_SECONDS`, stops the child **and every process
it started** (the worker's ``--setup-cards`` / ``--setup-apply``) by
PID with psutil (:func:`kill_tree`). A child that ended on its own just
before that, with a valid result line, is still reported by it.

Accepted: if the launcher itself is killed hard (no handler runs), the
child and its worker command are left to end on their own bounds.

The result is the child's last stdout line, checked against its exit
code (:func:`parsed`); otherwise the reason is the child's reason file
(``components.failure_reason``), and the run is exit 2.
"""
from __future__ import annotations

import json
import logging
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from launcher import components
from launcher import loop_decisions as ld

logger = logging.getLogger(__name__)

# The exit codes of ``run_manager --setup --answers`` (``setup_mode.result_line``).
EXIT_SAVED = 0
EXIT_INVALID = 1
EXIT_FAILED = 2
CHILD_CODES = frozenset({EXIT_SAVED, EXIT_INVALID, EXIT_FAILED})

START_LOG = "unattended-start.log"
SETUP_LOG = "unattended-setup.log"
# The child's own bounds: a frozen start and Django setup (about 30 s on a slow disk), the
# database probe (``db_probe.PROBE_TIMEOUT_SECONDS``, 5 s), one ``--setup-cards`` (20 s, then a
# 5 s kill wait) and one ``--setup-apply`` with its enrollment (30 s, then 5 s), in all about
# 95 s; 240 s leaves more than twice that for a busy machine.
RUN_TIMEOUT_SECONDS = 240.0
WAIT_SLICE_SECONDS = 0.25
KILL_WAIT_SECONDS = 10.0
STOP_SIGNALS = ("SIGINT", "SIGTERM", "SIGBREAK")  # SIGBREAK exists on Windows only


def failed_result(error: str) -> dict:
    return {"ok": False, "mode": None, "errors": [error]}


@dataclass(frozen=True)
class Outcome:
    """The exit code and the result of one unattended run."""

    code: int
    result: dict

    @property
    def skipped(self) -> Optional[str]:
        return self.result.get("skipped")

    @property
    def setup_kind(self) -> Optional[str]:
        """``SETUP_UNATTENDED`` after a saved setup; ``None`` when skipped or not saved."""
        return ld.SETUP_UNATTENDED if self.code == EXIT_SAVED and not self.skipped else None


def failed(error: str) -> Outcome:
    logger.error("Unattended setup refused or failed: %s", error)
    return Outcome(EXIT_FAILED, failed_result(error))


class StopRequests:
    """While open, the stop signals only set :attr:`requested` (module doc); the old handlers come back after."""

    def __init__(self) -> None:
        self.requested = threading.Event()
        self._old: dict = {}

    def _handler(self, signum, frame) -> None:
        del signum, frame
        self.requested.set()

    def __enter__(self) -> "StopRequests":
        if threading.current_thread() is threading.main_thread():
            for name in STOP_SIGNALS:
                sig = getattr(signal, name, None)
                if sig is not None:
                    self._old[sig] = signal.signal(sig, self._handler)
        return self

    def __exit__(self, *exc_info) -> None:
        for sig, old in self._old.items():
            signal.signal(sig, old)


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill ``proc`` and every process under it, by PID (listed before anything is killed)."""
    import psutil

    try:
        below = psutil.Process(proc.pid).children(recursive=True)
    except psutil.Error:
        below = []
    try:
        proc.kill()  # first, so it starts nothing more
    except OSError as exc:
        logger.warning("Could not kill unattended setup (pid %s): %s", proc.pid, exc)
    for child in below:
        try:
            child.kill()
        except psutil.Error:
            pass


def _valid(result) -> bool:
    return (isinstance(result, dict) and isinstance(result.get("ok"), bool)
            and (result.get("mode") is None or isinstance(result.get("mode"), str))
            and isinstance(result.get("errors"), list) and all(isinstance(e, str) for e in result["errors"])
            and (result.get("skipped") is None or isinstance(result.get("skipped"), str)))


def parsed(stdout: bytes, code: Optional[int]) -> Optional[Outcome]:
    """The child's last stdout line as the outcome when it is valid and fits ``code``, else ``None``."""
    lines = [line for line in (stdout or b"").decode("utf-8", "replace").splitlines() if line.strip()]
    try:
        result = json.loads(lines[-1]) if lines else None
    except ValueError:
        return None
    if not (_valid(result) and code in CHILD_CODES and result["ok"] == (code == EXIT_SAVED)):
        return None
    kept = {key: result[key] for key in ("ok", "mode", "errors")}
    if result.get("skipped") is not None:
        kept["skipped"] = result["skipped"]
    return Outcome(code, kept)


def parse_child(stdout: bytes, code: int, start_log: Path) -> Outcome:
    """:func:`parsed`, else exit 2 with the child's failure reason."""
    outcome = parsed(stdout, code)
    if outcome is not None:
        return outcome
    reason = components.failure_reason(start_log, code, "Unattended setup")
    return failed(f"{reason}; see {start_log.parent / SETUP_LOG}")


def _wait(proc: subprocess.Popen, stops: StopRequests, deadline: float, clock):
    """``(stdout, None)`` once it ends, else ``(None, why it must be stopped)``."""
    while True:
        try:
            stdout, _stderr = proc.communicate(timeout=WAIT_SLICE_SECONDS)
            return stdout, None
        except subprocess.TimeoutExpired:
            pass  # retrying communicate loses no output
        if stops.requested.is_set():
            return None, "was interrupted"
        if clock() >= deadline:
            return None, f"did not finish within {RUN_TIMEOUT_SECONDS:.0f} s"


def _stop(proc: subprocess.Popen, why: str, start_log: Path) -> Outcome:
    kill_tree(proc)
    try:
        stdout, _stderr = proc.communicate(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        logger.error("Unattended setup (pid %s) did not end after kill", proc.pid)
        stdout = b""
    raced = parsed(stdout, proc.returncode)
    if raced is not None:  # it ended on its own just before the kill
        return raced
    return failed(f"Unattended setup {why}; it was stopped. See {start_log.parent / SETUP_LOG}")


def run_child(answers: Path, setup_env: Mapping[str, str], logs_dir: Path, clock=time.monotonic) -> Outcome:
    """Run the child to its end, or stop it (module doc)."""
    start_log = logs_dir / START_LOG
    with StopRequests() as stops:
        try:
            proc = components.start_unattended_setup(answers, setup_env, start_log)
        except Exception as exc:  # noqa: BLE001 - a missing program or an unusable log: one clear failure
            logger.exception("Unattended setup could not start")
            return failed(f"Unattended setup could not start: {exc}")
        logger.info("Unattended setup from %s started (pid %s)", answers, proc.pid)
        stdout, why = _wait(proc, stops, clock() + RUN_TIMEOUT_SECONDS, clock)
        if why is not None:
            return _stop(proc, why, start_log)
        outcome = parse_child(stdout, proc.returncode, start_log)
    logger.info("Unattended setup ended with exit code %s (launcher exit %s)", proc.returncode, outcome.code)
    return outcome
