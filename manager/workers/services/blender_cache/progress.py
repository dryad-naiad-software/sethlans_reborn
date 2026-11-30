# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the runner's one fetch is doing right now, in memory (D10 as amended 2026-11-29, BS-WK-10).

The runner thread writes it (``fetcher.fetch``); the metadata view reads it
to build the 202 ``retry_after`` hint (``retry_hint``). Both run in the
serving process: the view answers 202 only while this process's runner is
alive (BS-MGR-10), so no database field is needed. Nothing here is kept
across a restart; a fetch with no record is "unknown" to the hint.

Phases of one fetch:

- ``looking_up``: the disk check and the release list (``find_build``);
- ``checking``: hashing a file already in place (BS-MGR-6);
- ``downloading``: bytes written so far and the declared total of the
  current attempt (each source tried starts again at 0).

Times are ``time.monotonic()`` seconds; ``clock`` is injectable for tests.
"""

import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Optional

LOOKING_UP = 'looking_up'
CHECKING = 'checking'
DOWNLOADING = 'downloading'


@dataclass(frozen=True)
class FetchProgress:
    """One snapshot of the current fetch; ``started`` is when the phase (or download attempt) began."""

    pk: int
    phase: str
    started: float
    done: int = 0
    total: Optional[int] = None


_lock = threading.Lock()
_current: dict = {'progress': None}


def current() -> Optional[FetchProgress]:
    """The current fetch's snapshot, or None when the runner is not fetching."""
    with _lock:
        return _current['progress']


def begin(pk: int, phase: str = LOOKING_UP, clock: Callable[[], float] = time.monotonic) -> None:
    """Record that the fetch of row ``pk`` is in ``phase`` from now on."""
    with _lock:
        _current['progress'] = FetchProgress(pk=pk, phase=phase, started=clock())


def downloading(pk: int, clock: Callable[[], float] = time.monotonic) -> Callable[[int, Optional[int]], None]:
    """A ``progress(written, total)`` callback for ``download_build`` that records the fetch of ``pk``.

    ``written`` 0 starts a new attempt (the clock starts again).
    """
    def report(written: int, total: Optional[int]) -> None:
        with _lock:
            now = _current['progress']
            if written == 0 or now is None or now.pk != pk or now.phase != DOWNLOADING:
                _current['progress'] = FetchProgress(pk=pk, phase=DOWNLOADING, started=clock(), total=total)
            else:
                _current['progress'] = replace(now, done=written, total=total)
    return report


def clear(pk: int) -> None:
    """Forget the fetch of ``pk`` (a record of another row is left alone)."""
    with _lock:
        now = _current['progress']
        if now is not None and now.pk == pk:
            _current['progress'] = None


def reset_for_tests() -> None:
    with _lock:
        _current['progress'] = None
