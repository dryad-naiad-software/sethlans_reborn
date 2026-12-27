# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The summed RAM of a launch's processes on a system without Job Objects (UL-MEM-3).

Each sum is read in a daemon thread of its own, one at a time: the figures of
a process that hangs in a graphics driver may never come, and the job thread
must still see a cancel. ``poll`` never waits.

A sum that takes long walks a lot of memory and holds up the program while it
does, so the next one starts later, at most ``MAX_PAUSE_SECONDS`` (well below
the age at which the RAM ledger calls a figure stale).
"""
import threading
import time
from typing import Callable, Iterable, List, NamedTuple, Optional, Tuple, Union

from sethlans_worker_agent.unreal_executor.process_memory import ProcessMemoryError, ProcessMemoryGone

STUCK_SECONDS = 10.0
PAUSE_FACTOR = 9  # at least nine tenths of the time without a reading
MAX_PAUSE_SECONDS = 4.0


class Sums(NamedTuple):
    ws: int
    commit: int
    largest_commit: int  # of a single process
    counted: int


def _start_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name='unreal-ram', daemon=True).start()


class SessionRam:
    """The job thread calls ``poll``; the reading thread only appends to its own box."""

    def __init__(self, read: Callable[[int], Tuple[int, int]], start: Optional[Callable] = None,
                 clock: Callable[[], float] = time.monotonic):
        self._read, self._start, self._clock = read, start or _start_thread, clock
        self._box: Optional[list] = None  # of the reading under way: [(result, ended at)] once it is done
        self._started = 0.0
        self._next_at = 0.0

    def poll(self, procs: Iterable) -> Union[Sums, str, None]:
        """The sums read since the last call, what failed, or None; starts the next reading of ``procs``."""
        now, result = self._clock(), None
        if self._box is not None:
            if not self._box:
                return "The RAM of the Unreal processes did not come" if now - self._started > STUCK_SECONDS else None
            result, ended = self._box[0]
            self._box = None
            self._next_at = ended + min(MAX_PAUSE_SECONDS, PAUSE_FACTOR * (ended - self._started))
        if now >= self._next_at:
            box, waiting = [], list(procs)
            self._box, self._started = box, now
            self._start(lambda: box.append((self._sum(waiting), self._clock())))
        return result

    def _sum(self, procs: List) -> Union[Sums, str]:
        figures = []
        for proc in procs:
            try:
                figure = self._read(proc.pid)
            except ProcessMemoryGone:
                continue
            except ProcessMemoryError as exc:
                if proc.is_running():
                    return f"RAM of Unreal process {proc.pid} could not be read ({exc})"
                continue
            except Exception as exc:  # noqa: BLE001 - an answer always comes, or the launch would look stuck
                return f"RAM of Unreal process {proc.pid} could not be read ({type(exc).__name__})"
            if proc.is_running():  # else the PID may have been another program's at the read
                figures.append(figure)
        return Sums(sum(ws for ws, _commit in figures), sum(commit for _ws, commit in figures),
                    max((commit for _ws, commit in figures), default=0), len(figures))
