# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""One start of the frozen launcher in ``tools/install_smoke.py``.

:class:`LauncherRun` starts the launcher in its own process group with
stdout and stderr in two files, remembers its process tree
(``_install_smoke_teardown.ProcessTree``) on every poll, and waits for
one condition at a time with a deadline (:meth:`LauncherRun.wait_for`):
it fails at once when the launcher has ended.
"""

from __future__ import annotations

import pathlib
import subprocess
from time import monotonic, sleep
from typing import Callable

from _install_smoke_teardown import ProcessTree
from _setup_smoke_proc import SmokeFailure, group_flags

POLL_SECONDS = 0.5
STOP_SECONDS = 60.0  # the launcher's own stop of the manager, the worker, both Caddies and the tray

Probe = Callable[[], tuple[object, list[str]]]


class LauncherRun:
    """One launcher process, its logs and its tree."""

    def __init__(self, argv: list[str], env: dict, logs: tuple[pathlib.Path, pathlib.Path]):
        self.argv = argv
        self.logs = logs
        self._handles = [open(path, "wb") for path in logs]
        print(f"Starting {' '.join(argv)}")
        self.proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=self._handles[0],
                                     stderr=self._handles[1], **group_flags())
        self.tree = ProcessTree(self.proc.pid)
        self.stopped = False

    def wait_for(self, what: str, probe: Probe, seconds: float) -> object:
        """Poll ``probe`` (``(value, problems)``) until it has no problem; return its value.

        Fails when the launcher ends first or ``seconds`` pass; the last problems are named.
        """
        started = monotonic()
        while True:
            self.tree.refresh()
            value, problems = probe()
            if not problems:
                print(f"  {what} after {monotonic() - started:.1f}s")
                return value
            code = self.proc.poll()
            if code is not None:
                raise SmokeFailure(f"the launcher exited {code} while waiting for {what}: {'; '.join(problems)}")
            if monotonic() - started >= seconds:
                raise SmokeFailure(f"no {what} within {seconds:.0f}s: {'; '.join(problems)}")
            sleep(POLL_SECONDS)

    def stop(self, grace: float = STOP_SECONDS) -> list:
        """End the launcher and every process found under it; return what still runs."""
        if self.stopped:
            return []
        self.stopped = True
        left = self.tree.stop(grace)
        self._flush()
        return left

    def kill(self) -> None:
        """The watchdog's stop: no grace, and also while a :meth:`stop` is under way."""
        self.stopped = True
        self.tree.stop(0.0)
        self._flush()

    def _flush(self) -> None:
        for handle in self._handles:
            try:
                handle.flush()
            except (OSError, ValueError):
                pass

    def close(self) -> None:
        for handle in self._handles:
            handle.close()


def stop_all(runs: list[LauncherRun]) -> list[str]:
    """Stop every run; the PIDs still running afterwards (an empty list when all ended)."""
    return [str(proc.pid) for run in runs for proc in run.stop()]
