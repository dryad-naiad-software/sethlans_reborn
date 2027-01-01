# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which frames a warm-up visits, and the frame ranges a warm-up mark is made of (#802, #806).

A range is ``(first, last, warm_at)``: both ends inclusive, ``warm_at`` in epoch seconds. ``warmup`` stores the
ranges and decides which are recent enough; the functions that take ranges take only those that are.

``plan`` is for a job with a frame range (a sequence piece, a sound render). It visits the first frame of every shot
of the **whole sequence** when these are ``WHOLE_VISITS`` or fewer, so the next job of the sequence needs no warm-up
of its own. With more shots, or when the prep found no camera cut, it visits the shots of the job's own frames, and
counts for those frames only. Shots beyond ``MAX_VISITS`` are left out, and the mark then ends before the first of
them.

``steps`` is for a memory test or a one-frame job: the job's own frames and every shot start of the whole sequence,
and in a shot of more than ``LONG_SHOT_FRAMES`` one more visit each time that many frames have passed (#912). Only
when the prep found no camera cut behind the first frame is it a stride over the sequence: nobody knows then where
shots begin. Both are thinned until all of it is ``MAX_STEPS`` visits at most, so that a long sequence ends inside the
warm-up's time limit. When not even the shot starts fit, some are chosen evenly over the sequence, and the warm-up
counts only for the shots it visited. A second memory test can need less (``warmup_second_test``).

A mark means that every shot start of its frames was visited (without a known cut: the stride), never every frame.
What exists only in the middle of a shot is prepared by the render that first shows it.
"""
from typing import List, NamedTuple, Optional, Sequence, Tuple

Frames = Tuple[int, int]
Range = Tuple[int, int, float]

# At the default 4 s a visit and 60 s of drawing at the end, inside the default limit of 3600 s for the whole warm-up,
# without the time Unreal needs for all shaders at every shot start and to finish what it prepares (``warmup_end``):
WHOLE_VISITS = 64          # plan, the whole sequence: about 5 minutes
MAX_VISITS = 256           # plan, the job's own frames: about 18 minutes; sethlans_warm_up.py visits no more
MAX_STEPS = 512            # steps: about 35 minutes, which leaves 25 for the start and all that; the
#                            script leaves out calls for all shaders when the time gets short
LONG_SHOT_FRAMES = 240     # steps: 10 s at 24 frames a second; the longest shots of the projects known are 147 and 212
WHOLE: Frames = (-2 ** 31, 2 ** 31 - 1)  # every frame a sequence can have (Unreal's frame numbers are 32 bit)
MERGE_SECONDS = 24 * 3600  # neighbours this close in age become one range, with the older time
MAX_RANGES = 512           # per sequence; the oldest go first and warm up again


class Plan(NamedTuple):
    counts_for: Tuple[Frames, ...]      # the frames the warm-up may mark; none: it marks nothing
    frames: Optional[List[int]] = None  # the only frames to visit; None: the job's own, the cuts and the stride
    step: int = 1                       # the stride and the cuts for that
    cuts: Tuple[int, ...] = ()
    said: str = ''                      # how many visits and by which rule, for the summary


def rendered(piece) -> Frames:
    """The frames of a piece or sound render, its lead-in included."""
    return piece.first, piece.end


def _starts(playback: Frames, cut_starts: Sequence[int]) -> List[int]:
    """The first frame of every shot of the playback range (its end is exclusive)."""
    first, end = playback
    return sorted({first} | {cut for cut in cut_starts if first <= cut < end})


def plan(piece, cut_starts: Sequence[int], playback: Frames) -> Plan:
    own = {piece.first} | {start for _index, start, _end in piece.shots}
    if any(playback[0] <= cut < playback[1] for cut in cut_starts):
        everything = own | set(_starts(playback, cut_starts))
        if len(everything) <= WHOLE_VISITS:
            return Plan((WHOLE,), sorted(everything))
    starts = sorted(own | {cut for cut in cut_starts if piece.first <= cut <= piece.end})
    last = starts[MAX_VISITS] - 1 if len(starts) > MAX_VISITS else piece.end
    return Plan(((piece.first, last),), starts[:MAX_VISITS])


def _evenly(values: Sequence[int], count: int) -> List[int]:
    """``count`` (2 or more) of the values, evenly spread, the first and the last included."""
    if len(values) <= count:
        return list(values)
    return [values[round(i * (len(values) - 1) / (count - 1))] for i in range(count)]


def _visited_shots(starts: Sequence[int], visits: set, end: int) -> Tuple[Frames, ...]:
    """The shots (neighbours as one) with a visited frame."""
    found: List[Frames] = []
    ordered, at = sorted(visits), 0
    for start, following in zip(starts, [*starts[1:], end]):
        while at < len(ordered) and ordered[at] < start:
            at += 1
        if at < len(ordered) and ordered[at] < following:
            if found and found[-1][1] == start - 1:
                start = found.pop()[0]
            found.append((start, following - 1))
    return tuple(found)


def _inside_long_shots(starts: Sequence[int], end: int) -> List[int]:
    return [frame for start, following in zip(starts, [*starts[1:], end])
            for frame in range(start + LONG_SHOT_FRAMES, following, LONG_SHOT_FRAMES)]


def _at_the_cuts(kept: set, starts: Sequence[int], playback: Frames) -> Plan:
    """The shot starts and what lies inside long shots, which is thinned to fit beside them (#912)."""
    first, end = playback
    inside, room = [frame for frame in _inside_long_shots(starts, end) if frame not in kept], MAX_STEPS - len(kept)
    inside = _evenly(inside, room) if room > 1 else inside[:room]
    return Plan((WHOLE,), step=end - first, cuts=tuple(sorted({*starts, *inside})), said=f'{len(kept) + len(inside)} (cuts)')


def steps(own: Sequence[int], cut_starts: Sequence[int], playback: Frames, step: int) -> Plan:
    (first, end), starts = playback, _starts(playback, cut_starts)
    kept = set(own) | set(starts)
    if len(kept) > MAX_STEPS:  # a stride as long as the sequence visits its first frame only
        chosen = _evenly([start for start in starts if start not in own], MAX_STEPS - len(own) - 1)
        visits = {first, *own, *chosen}
        return Plan(_visited_shots(starts, visits, end), step=max(1, end - first), cuts=tuple(chosen),
                    said=f'{len(visits)} (cuts)')
    if len(starts) > 1:
        return _at_the_cuts(kept, starts, playback)
    if len(kept | set(range(first, end, step))) > MAX_STEPS:
        room = MAX_STEPS - len(kept)
        step = -(-(end - first) // room) if room else end - first
    return Plan((WHOLE,), step=step, cuts=tuple(cut_starts),
                said=f'{len(kept | set(range(first, end, step)))} (every {step} frames)')


def _is_number(value, kinds) -> bool:
    return isinstance(value, kinds) and not isinstance(value, bool)


def is_range(item) -> bool:
    """A stored range that can be read (the mark is a file; it can hold anything)."""
    return (isinstance(item, (list, tuple)) and len(item) == 3 and _is_number(item[0], int) and _is_number(item[1], int)
            and _is_number(item[2], (int, float)) and item[0] <= item[1])


def covers(ranges: Sequence[Range], frames: Frames) -> bool:
    """Every one of ``frames`` is in one of the ranges."""
    missing, last = frames
    for first, end, _warm_at in sorted(ranges):
        if first > missing:
            return False
        missing = max(missing, end + 1)
        if missing > last:
            return True
    return False


def _without(old: Range, frames: Frames) -> List[Range]:
    """What is left of ``old`` beside ``frames``."""
    first, last, warm_at = old
    parts = [(first, min(last, frames[0] - 1), warm_at), (max(first, frames[1] + 1), last, warm_at)]
    return [part for part in parts if part[0] <= part[1]]


def add(ranges: Sequence[Range], frames: Frames, warm_at: float) -> List[Range]:
    """The ranges after a warm-up of ``frames``: sorted, without overlap, neighbours of about one age merged."""
    parts = [part for old in ranges for part in _without(old, frames)] + [(*frames, warm_at)]
    merged: List[Range] = []
    for part in sorted(parts):
        before = merged[-1] if merged else None  # they do not overlap, so a neighbour starts one frame later
        if before and part[0] == before[1] + 1 and abs(part[2] - before[2]) <= MERGE_SECONDS:
            merged[-1] = (before[0], part[1], min(before[2], part[2]))
        else:
            merged.append(part)
    return sorted(sorted(merged, key=lambda item: item[2])[-MAX_RANGES:])
