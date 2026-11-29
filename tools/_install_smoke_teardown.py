# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The processes ``tools/install_smoke.py`` started, and how they end (issue #198).

:class:`ProcessTree` starts from the one launcher PID the smoke spawned
and remembers every process found under it while the smoke runs
(:meth:`ProcessTree.refresh`, called on every poll), as ``psutil.Process``
objects, which hold the PID and its start time. A process the launcher
started and then lost (its parent ended, so it was re-parented) is still
ended, and a PID reused by another process since is never signalled
(``is_running`` compares the start time). Nothing is ever found by name
or command line.

:meth:`ProcessTree.stop`: the launcher first (POSIX: SIGTERM, its own
graceful stop of the manager, worker, Caddy and tray; Windows has no
such signal for a windowed program, so it ends at once), then every
remembered process still running: terminate, then kill.
"""

from __future__ import annotations

import threading

import psutil

_GONE = (psutil.NoSuchProcess, psutil.AccessDenied, OSError)
KILL_WAIT_SECONDS = 5.0


class ProcessTree:
    """The launcher and everything found under it (module doc)."""

    def __init__(self, pid: int, process_type=psutil.Process, wait_procs=psutil.wait_procs):
        self._wait_procs = wait_procs
        self._lock = threading.RLock()  # the watchdog may stop it (a thread, or SIGALRM on this thread)
        try:
            self.root = process_type(pid)
        except _GONE:  # it has already ended: nothing to remember
            self.root = None
        # psutil.Process compares and hashes by PID and start time, so a reused PID is a new entry
        self.seen: set = set() if self.root is None else {self.root}

    def _alive(self) -> list:
        alive = []
        for proc in list(self.seen):
            try:
                if proc.is_running():
                    alive.append(proc)
            except _GONE:
                pass
        return alive

    def refresh(self) -> None:
        """Remember every process now under a remembered one that still runs."""
        with self._lock:
            for proc in self._alive():
                try:
                    children = proc.children(recursive=True)
                except _GONE:
                    continue
                self.seen.update(children)

    def stop(self, grace: float) -> list:
        """End the launcher (``grace`` seconds for its own stop), then the rest; return what still runs."""
        with self._lock:
            self.refresh()
            if self.root is not None and any(proc is self.root for proc in self._alive()):
                _signal(self.root, "terminate")
                self._wait_procs([self.root], timeout=grace)
            self.refresh()
            alive = self._alive()
            for proc in alive:
                _signal(proc, "terminate")
            _gone, alive = self._wait_procs(alive, timeout=KILL_WAIT_SECONDS)
            for proc in alive:
                _signal(proc, "kill")
            self._wait_procs(alive, timeout=KILL_WAIT_SECONDS)
            return self._alive()


def _signal(proc, how: str) -> None:
    try:
        getattr(proc, how)()
    except _GONE:
        pass


__all__ = ["ProcessTree"]
