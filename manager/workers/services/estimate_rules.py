# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The arithmetic of the render estimates (#857): plain numbers in, plain numbers out, "now" given by the caller.

*Work* is the size of a piece: 1 for a Blender frame or tile, the rendered frames (lead-in included)
for an Unreal piece.  The *pace* is the seconds one unit of work took on the farm, start-up and
downloads included, because that is what the wait really costs.
"""

import math

MAX_SHARE = 0.95  # a running piece is never called finished
MINUTE = 60
HOUR = 60 * MINUTE


def pace_of(finished):
    """Seconds per unit of work of the ``finished`` pieces, ``(work, seconds)`` pairs; ``None`` without one."""
    finished = list(finished)
    work = sum(size for size, _seconds in finished)
    return sum(seconds for _size, seconds in finished) / work if work > 0 else None


def share_done(work, started_at, pace, now):
    """The estimated finished share (0 to ``MAX_SHARE``) of a running piece; a clock that jumped back counts as 0."""
    if started_at is None:
        return 0.0
    elapsed = max(0.0, (now - started_at).total_seconds())
    return min(elapsed / (pace * work), MAX_SHARE)


def percent_done(work, started_at, pace, now):
    """``share_done`` as a whole percentage."""
    return round(100 * share_done(work, started_at, pace, now))


def seconds_left(work_left, running, pace, now):
    """Seconds until those pieces are rendered, with as many machines at work as now; not rounded.

    ``work_left`` counts the running pieces and the waiting ones that will render; ``running`` holds the
    ``(work, started_at)`` of the running ones.  Never less than the longest single rest: more machines do not
    make one piece faster.  ``None`` while nothing runs.
    """
    if not running:
        return None
    finished = [share_done(work, started_at, pace, now) * work for work, started_at in running]
    longest = max(work - done for (work, _started_at), done in zip(running, finished))
    return pace * max((work_left - sum(finished)) / len(running), longest)


def shown_seconds(seconds):
    """The number to show, no finer than the estimate is good for.

    To the nearest minute below 10 minutes (at least one), 5 minutes below 2 hours, 30 minutes above.
    """
    if seconds < 10 * MINUTE:
        step = MINUTE
    elif seconds < 2 * HOUR:
        step = 5 * MINUTE
    else:
        step = 30 * MINUTE
    return max(MINUTE, math.floor(seconds / step + 0.5) * step)
