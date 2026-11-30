# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``retry_after`` hint of a 202 build answer (D10 as amended 2026-11-29, BS-WK-10).

While the manager answers ``queued`` or ``fetching``, the worker asks again
after a growing delay and follows this hint when sent. The hint is whole
seconds, 2-60, from what the runner is doing (``progress``):

- the runner checks a file already in place: 2 s; it reads the release list: 5 s;
- it downloads with bytes and a declared total known: the remaining time at
  the rate so far, rounded up and clamped to 2-60;
- ``queued`` (also a FAILED row whose retry time has come) with an idle
  runner: 3 s, only for the ask that just woke it (``runner.wake_if_idle``;
  it claims the row at once), else 15 s: a runner not woken may claim it
  only at its next round. ``queued`` behind another row's fetch: that
  fetch's hint (this one cannot start sooner);
- anything else is unknown: 15 s.

A pure function: no database, no clock of its own.
"""

import math
from typing import Optional

from .progress import CHECKING, DOWNLOADING, LOOKING_UP, FetchProgress

MIN_SECONDS = 2
MAX_SECONDS = 60
CHECKING_SECONDS = 2
LOOKING_UP_SECONDS = 5
IDLE_QUEUED_SECONDS = 3
UNKNOWN_SECONDS = 15


def clamp(seconds: float) -> int:
    """``seconds`` rounded up to a whole second, within 2-60."""
    return max(MIN_SECONDS, min(MAX_SECONDS, math.ceil(seconds)))


def _download_estimate(progress: FetchProgress, now: float) -> int:
    total, done, elapsed = progress.total, progress.done, now - progress.started
    if total is None or total <= 0 or done <= 0 or elapsed <= 0:
        return UNKNOWN_SECONDS
    if done >= total:
        return MIN_SECONDS
    return clamp((total - done) * elapsed / done)


def fetch_estimate(progress: FetchProgress, now: float) -> int:
    """The hint for the fetch ``progress`` describes, ``now`` on the same clock as ``progress.started``."""
    if progress.phase == CHECKING:
        return CHECKING_SECONDS
    if progress.phase == LOOKING_UP:
        return LOOKING_UP_SECONDS
    if progress.phase == DOWNLOADING:
        return _download_estimate(progress, now)
    return UNKNOWN_SECONDS


def retry_after_seconds(answer: str, pk: int, progress: Optional[FetchProgress], now: float,
                        woke: bool = False) -> int:
    """The hint for row ``pk`` answered ``answer`` ('queued' or 'fetching'); always 2-60.

    ``woke``: this ask woke the idle runner for the row.
    """
    if answer == 'fetching':
        if progress is None or progress.pk != pk:
            return UNKNOWN_SECONDS
        return fetch_estimate(progress, now)
    if progress is None:
        return IDLE_QUEUED_SECONDS if woke else UNKNOWN_SECONDS
    return fetch_estimate(progress, now)
