# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A child of the launcher notices that the launcher is gone (FR-19c, #610).

The launcher names itself to its children in ``SETHLANS_LAUNCHER_PID``. A
child reads it once, removes it (so nothing it starts inherits it) and notes
the launcher's start mark (``shared.process_mark``). Without the variable
nothing is watched. "Gone" takes two checks in a row, and any doubt counts
as "still there": a wrong "gone" would stop a healthy render.

* The tray polls :func:`is_launcher_alive` and ends itself. It never kills
  anything below it.
* The worker, the manager and setup mode call :func:`start` with their normal
  stop request. Once the launcher is gone they have ``limit`` seconds; then
  what is below them is killed and the process ends (``os._exit``). At a
  normal end they call :func:`finish`, which kills what is still below them.
  Both do nothing while the launcher lives.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, MutableMapping, Optional

from shared import process_mark
from shared.processes_below import processes_below
from shared.launcher_names import LAUNCHER_PID_ENV

logger = logging.getLogger(__name__)

CHECK_SECONDS = 2.0
CHECKS_TO_BE_GONE = 2
# How long the end waits for work that must not be cut off (``hold``).
HOLD_SECONDS = 10.0
EXIT_AT_LIMIT = 1


def take_pid(environ: Optional[MutableMapping[str, str]] = None) -> int:
    """The launcher's PID, removed from ``environ``; 0 when there is none to watch."""
    environ = os.environ if environ is None else environ
    raw = environ.pop(LAUNCHER_PID_ENV, "")
    if not raw:
        return 0
    try:
        pid = int(raw)
    except ValueError:
        pid = 0
    if pid <= 0:
        logger.warning("Invalid %s=%r; ignoring", LAUNCHER_PID_ENV, raw)
        return 0
    return pid


class Launcher:
    """The launcher process as noted at this child's start."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._misses = 0
        self._mark: Optional[process_mark.StartMark] = None
        try:
            self._mark = process_mark.start_mark(pid)
        except process_mark.ProcessGone:
            pass  # the checks will find the same
        except Exception as exc:  # noqa: BLE001 - a doubt: only "no such process" counts from here on
            logger.warning("Could not note the launcher's start: %s", exc)

    def _looks_gone(self) -> bool:
        try:
            mark = process_mark.start_mark(self.pid)
        except process_mark.ProcessGone:
            return True
        except Exception:  # noqa: BLE001 - every doubt means it is still there
            return False
        return self._mark is not None and not process_mark.same_mark(self._mark, mark)

    def check(self) -> bool:
        """One check; True once :data:`CHECKS_TO_BE_GONE` checks in a row said gone."""
        self._misses = self._misses + 1 if self._looks_gone() else 0
        return self._misses >= CHECKS_TO_BE_GONE


def kill_below() -> None:
    """Kill every process below this one, all listed before the first is killed."""
    try:
        import psutil

        below = processes_below(psutil.Process())
    except Exception:  # noqa: BLE001 - nothing can be listed; the process ends all the same
        return
    for child in below:
        try:
            child.kill()  # psutil refuses a PID that was reused since the listing
        except Exception:  # noqa: BLE001 - already gone, or not ours to kill
            pass


class Watch(threading.Thread):
    """Watches until the launcher is gone, whatever else is stopping this process."""

    def __init__(self, launcher: Launcher, on_gone: Callable[[], None], limit: float,
                 hold: Optional[threading.Lock], interval: float,
                 exit_now: Callable[[int], None] = os._exit) -> None:
        super().__init__(name="launcher-watch", daemon=True)
        self.gone = threading.Event()
        self._launcher = launcher
        self._on_gone = on_gone
        self._limit = limit
        self._hold = hold
        self._interval = interval
        self._exit_now = exit_now

    def run(self) -> None:
        while True:
            time.sleep(self._interval)
            if self._launcher.check():
                self.found_gone()
                return

    def found_gone(self) -> None:
        """Start the limit first, then ask for the normal stop."""
        self.gone.set()
        timer = threading.Timer(self._limit, self.at_limit)
        timer.daemon = True
        try:
            timer.start()
        finally:  # no thread left for the limit: still ask for the stop
            self._on_gone()

    def end_below(self) -> None:
        """Wait for ``hold`` (and keep it, so that work is not begun again), then kill below."""
        if self._hold is not None:
            self._hold.acquire(timeout=HOLD_SECONDS)
        kill_below()

    def at_limit(self) -> None:
        self.end_below()
        try:  # not through logging: a stuck thread may hold its lock
            os.write(2, b"The launcher is gone and the stop took too long; ending now.\n")
        except OSError:
            pass
        self._exit_now(EXIT_AT_LIMIT)


_watch: Optional[Watch] = None


def start(on_gone: Callable[[], None], limit: float, *, hold: Optional[threading.Lock] = None,
          interval: float = CHECK_SECONDS) -> Optional[Watch]:
    """Watch the launcher named in the environment; the thread, else ``None``.

    :param on_gone: this program's normal stop request; it logs why.
    :param limit: seconds from "gone" to the forced end.
    :param hold: held by work that the end waits for.
    """
    global _watch
    pid = take_pid()
    if not pid:
        return None
    _watch = Watch(Launcher(pid), on_gone, limit, hold, interval)
    _watch.start()
    return _watch


def finish() -> None:
    """At a normal end: when the launcher was found gone, leave nothing running below."""
    if _watch is not None and _watch.gone.is_set():
        _watch.end_below()


# --- The tray, which polls from its own thread ---

_polled: Optional[Launcher] = None
_initialized = False


def init() -> None:
    """Note the launcher at tray startup; without the variable the tray never ends itself."""
    global _polled, _initialized
    _initialized = True
    pid = take_pid()
    _polled = Launcher(pid) if pid else None


def is_launcher_alive() -> bool:
    """False once two calls in a row found the launcher gone; call at :data:`CHECK_SECONDS` apart."""
    if not _initialized:
        init()
    return _polled is None or not _polled.check()
