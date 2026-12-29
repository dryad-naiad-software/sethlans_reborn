# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Main memory while two Unreal jobs run on one computer (#803).

The RAM gate looks at the memory when a second job is claimed; from then on each running launch has a
``MemoryWatch``, asked on every round of its monitor loop, on its own job thread. ``low(now)`` returns why the
launch must end, or ``''``. Only the younger of two jobs is ever ended (``ram_ledger.claim_stop``): it has
usually lost less work, and the older one then runs alone. A job that runs alone is never ended.

* **Low** is less than ``FLOOR_MB`` of free physical RAM or of commit headroom. On Windows the commit limit is
  usually reached first (an Unreal process commits about its RAM plus its card memory), and an allocation over
  it fails at once. The gate admits a pair that leaves exactly its reserves, so a floor is never above half the
  RAM reserve or a quarter of the commit reserve; a reserve of 0 switches its floor off. File cache that the
  system can take back counts as free (``psutil``).
* **For ``LOW_SECONDS``** without a break, over ``MIN_READINGS`` readings at least, so a program that starts or a
  burst of shader compile workers ends nothing. One good reading, or a moment without another job, starts over.
* A figure that cannot be read is not low: no render ends for a missing figure (logged once).

``FLOOR_MB`` and ``LOW_SECONDS`` are estimates.
"""
import logging
from typing import Callable, Optional, Tuple

from sethlans_worker_agent.unreal_executor import reserve_local

logger = logging.getLogger(__name__)

FLOOR_MB = 2048
LOW_SECONDS = 10.0
MIN_READINGS = 3
MESSAGE = ("the computer ran low on main memory with two Unreal jobs ({free} MB of {what} left, low for {seconds} s); "
           "this one, the younger, goes back to the queue.")


class MemoryWatch:
    """One launch's watch; the job thread only."""

    def __init__(self, ledger, claim_id: str, readers: Optional[reserve_local.RamReaders] = None,
                 settings: Optional[reserve_local.RamSettings] = None):
        self._ledger = ledger
        self._claim_id = claim_id
        readers = readers or reserve_local.default_readers()
        settings = settings or reserve_local.RamSettings.from_config()
        self._checks = (
            ('RAM', readers.available_mb, min(FLOOR_MB, settings.ram_reserve_mb // 2)),
            ('commit', readers.commit_headroom_mb, min(FLOOR_MB, settings.commit_reserve_mb // 4)),
        )
        self._since: Optional[float] = None
        self._readings = 0
        self._logged = False

    def _start_over(self) -> str:
        self._since, self._readings = None, 0
        return ''

    def _read(self, what: str, reader: Callable[[], int]) -> Optional[int]:
        try:
            return int(reader())
        except Exception as exc:  # noqa: BLE001 - a missing figure never ends a render
            if not self._logged:
                self._logged = True
                logger.warning("The free %s could not be read while two Unreal jobs run (%s: %s).", what,
                               type(exc).__name__, exc)
            return None

    def _short(self) -> Optional[Tuple[str, int]]:
        """``(what, free MB)`` of the first figure under its floor, or ``None``."""
        for what, reader, floor in self._checks:
            free = self._read(what, reader) if floor > 0 else None
            if free is not None and free < floor:
                return what, free
        return None

    def low(self, now: float) -> str:
        """Why the launch must end now, or ``''``; the hold on a second Unreal job starts with the answer."""
        short = self._short() if self._ledger.is_younger(self._claim_id) else None
        if short is None:
            return self._start_over()
        if self._since is None:
            self._since = now
        self._readings += 1
        seconds = now - self._since
        if seconds < LOW_SECONDS or self._readings < MIN_READINGS:
            return ''
        if not self._ledger.claim_stop(self._claim_id):
            return self._start_over()
        what, free = short
        return MESSAGE.format(what=what, free=max(free, 0), seconds=int(seconds))


def for_launch(target) -> Optional[MemoryWatch]:
    """The watch of a launch that publishes to ``target`` (``runner_ram.RamTarget``); None when it does not."""
    return MemoryWatch(target.ledger, target.claim_id) if target is not None else None
