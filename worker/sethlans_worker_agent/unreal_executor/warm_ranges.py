# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which frames a warm-up visits, and the frame ranges a warm-up mark is made of (#802).

A range is ``(first, last, warm_at)``: both ends inclusive, ``warm_at`` in epoch seconds. ``warmup`` stores the
ranges and decides which are recent enough; the functions here take only ranges that are.

``plan`` is for a job with a frame range (a sequence piece, a sound render). It gives the frames the warm-up visits,
the first one the job renders in each shot, and the frames it may then mark: all the job renders, or, with more than
``MAX_VISITS`` shots, those up to the first shot that was left out.
"""
from typing import List, Sequence, Tuple

Frames = Tuple[int, int]
Range = Tuple[int, int, float]

MAX_VISITS = 64            # sethlans_warm_up.py visits no more for such a job
WHOLE: Frames = (-2 ** 31, 2 ** 31 - 1)  # every frame a sequence can have (Unreal's frame numbers are 32 bit)
MERGE_SECONDS = 24 * 3600  # neighbours this close in age become one range, with the older time
MAX_RANGES = 256           # per sequence; the oldest go first and warm up again


def rendered(piece) -> Frames:
    """The frames of a piece or sound render, its lead-in included."""
    return piece.first, piece.end


def _shot_starts(piece, cut_starts: Sequence[int]) -> List[int]:
    starts = {piece.first} | {start for _index, start, _end in piece.shots}
    return sorted(starts | {cut for cut in cut_starts if piece.first <= cut <= piece.end})


def plan(piece, cut_starts: Sequence[int]) -> Tuple[List[int], Frames]:
    """``(frames to visit, frames the warm-up then counts for)``."""
    starts = _shot_starts(piece, cut_starts)
    last = starts[MAX_VISITS] - 1 if len(starts) > MAX_VISITS else piece.end
    return starts[:MAX_VISITS], (piece.first, last)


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
