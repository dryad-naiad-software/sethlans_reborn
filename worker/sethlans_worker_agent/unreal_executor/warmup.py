# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Warm-up marker (Unreal foundation FR-UE-9, FR-UE-10, FR-UE-25; Dom U-5,
U-6, N-12; Conc L4).

The marker ``p/<key16>/warmup/<ov16>/<build>.json`` (slot 0; ``<build>-s<n>.json`` for
slot ``n``) holds::

    {"warmed": [{"map": ..., "sequence": ..., "ranges": [[first, last, <epoch seconds>], ...]}],
     "farm_defaults_version": 2, "cvars_sha256": "..."}

Reads and read-modify-writes happen under the **marker lock**, one
``threading.Lock`` per marker path (the bottom of the FR-PA-10 hierarchy:
nothing else is taken while it is held), with an atomic replace.

A normal job warms up iff not all of its frames are in recent ranges of its
(map, sequence) pair, the ``farm_defaults_version`` differs, or
``cvars_sha256`` differs from the SHA-256 of the job's canonical merged CVar
list; a mismatch replaces the ``warmed`` list. A pilot **always** warms up
(FR-UE-25) and records its warm-up on success like a normal one; a second
memory test on a warm place runs a short one that records nothing
(``warmup_second_test``, #828). FR-UE-10's
retry removes the pair first, all its ranges: a cancelled compilation shows
that the marks were wrong. The marker directory sits beside ``tree/`` (the
integrity check walks ``tree/`` only). An unreadable or oversized marker
reads as empty.

**Frames (#802).** A warm-up counts for what it visited (``warm_ranges``). A
sequence piece and a sound render visit every shot of a sequence with few shots
and mark ``warm_ranges.WHOLE``; of a longer one they visit and mark their own
frames only, and the ranges of several jobs add up. A pilot and a one-frame job
visit every shot of the whole sequence, or step through one without a known cut
(#912), and mark it, or, when it has more shots than fit (#806), the shots they
visited. So a mark means that every known shot start was visited, not every
frame. What was not warmed may still be compiling when a render needs it. A
pair without ``ranges`` (a marker from before this rule) does not count: nobody
knows which frames it was for.

**Age (#726).** A range's time is when the cache was last known warm for its
frames; one older than ``MAX_AGE_SECONDS`` no longer counts. Zen removes cache
entries nobody used for 14 days: UE starts zenserver with
``--gc-cache-duration-seconds 1209600`` (``[Zen.AutoLaunch] ExtraArgs``,
``BaseEngine.ini:2729`` of UE 5.8.4). The farm's own Zen folders
(``zen_private``) keep that value and ``zen_guard`` refuses a project that
changes it; the file cache beside it keeps entries longer (34 days). Ten
days leaves a margin for a long render and for the worker's clock.

* Each range has its own time: warming some frames says nothing about others.
* A range without a usable time, or with a time in the future (the clock was
  set back), does not count.
* ``record_success`` runs after a warm-up, and after a complete render without
  a cancelled compilation **that covered the whole sequence**. This assumes
  that reading an entry renews its age in Zen: zenserver comes as a program
  only, so the engine's source does not show it (its texts name a last access
  time). A render reads only what its own frames need. A job of one
  frame or of some of the shots, a pilot and a sound render therefore never
  renew the pair (``UeFlow._covers_sequence``).
"""
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import farm_defaults, warm_ranges, zen_private

logger = logging.getLogger(__name__)

NO_OVERLAY_OV16 = '0' * 16
MAX_MARKER_BYTES = 256 * 1024
MAX_PAIRS = 1000
MAX_AGE_SECONDS = 10 * 24 * 3600  # below Zen's 14 days without use (see "Age")

_locks_guard = threading.Lock()  # leaf lock over the dict below
_locks: Dict[str, threading.Lock] = {}


def now() -> float:
    """The wall clock of the marks (epoch seconds): the marker outlives the worker process."""
    return time.time()


def marker_path(entry_dir, overlay_sha256: str, build: str, slot: int = 0) -> Path:
    """``warmup/<ov16>/<build>.json`` for slot 0 (today's marker), ``<build>-s<n>.json`` for slot ``n``.

    A warm-up fills only its own slot's Zen DDC and driver shader cache, so each slot has its own marker.
    """
    ov16 = overlay_sha256[:16] if overlay_sha256 else NO_OVERLAY_OV16
    slot = zen_private.check_slot(slot)
    name = f"{build}.json" if slot == 0 else f"{build}-s{slot}.json"
    return Path(entry_dir) / 'warmup' / ov16 / name


def _lock_for(path: Path) -> threading.Lock:
    key = os.path.normcase(str(path))
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = _locks[key] = threading.Lock()
        return lock


def _read(path: Path) -> dict:
    try:
        st = fs_safe.lstat(path)
        if fs_safe.is_reparse(st) or st.st_size > MAX_MARKER_BYTES:
            return {}
        with open(fs_safe.long_path(path), 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _is_pair(item) -> bool:
    return (isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ('map', 'sequence'))
            and isinstance(item.get('ranges'), list))


def _pairs(data: dict) -> List[dict]:
    """The marker's pairs with their readable ranges; one without ranges is left out, so it warms up again."""
    raw = data.get('warmed')
    if not isinstance(raw, list):
        return []
    return [{'map': item['map'], 'sequence': item['sequence'],
             'ranges': [tuple(entry) for entry in item['ranges'] if warm_ranges.is_range(entry)]}
            for item in raw if _is_pair(item)]


def _others(data: dict, map_path: str, sequence: str) -> List[dict]:
    return [p for p in _pairs(data) if (p['map'], p['sequence']) != (map_path, sequence)]


def _is_fresh(warm_at, at: float) -> bool:
    """Not older than the limit and not in the future (compared only: a marker can hold any number)."""
    return at - MAX_AGE_SECONDS <= warm_at <= at


def _recent(data: dict, map_path: str, sequence: str, at: float) -> List[warm_ranges.Range]:
    """The pair's ranges that still count."""
    return [entry for pair in _pairs(data) if (pair['map'], pair['sequence']) == (map_path, sequence)
            for entry in pair['ranges'] if _is_fresh(entry[2], at)]


def _current(data: dict, cvars_sha: str) -> bool:
    return (data.get('farm_defaults_version') == farm_defaults.FARM_DEFAULTS_VERSION
            and data.get('cvars_sha256') == cvars_sha)


def _text(data: dict) -> str:
    """The marker as text a later read accepts: the pairs written longest ago go while it is too large."""
    text = json.dumps(data)
    while len(text) > MAX_MARKER_BYTES and len(data['warmed']) > 1:
        data = dict(data, warmed=data['warmed'][len(data['warmed']) // 4 + 1:])
        text = json.dumps(data)
    return text


def _write(path: Path, data: dict) -> None:
    for parent in (path.parent.parent, path.parent):
        fs_safe.ensure_owned_dir(parent)
    tmp = path.with_name(f"{path.name}.tmp-{uuid.uuid4().hex[:8]}")
    try:
        with open(fs_safe.long_path(tmp), 'w', encoding='utf-8') as handle:
            handle.write(_text(data))
        os.replace(fs_safe.long_path(tmp), fs_safe.long_path(path))
    finally:
        if fs_safe.lexists(tmp):
            os.unlink(fs_safe.long_path(tmp))


def needs_warmup(path, map_path: str, sequence: str, cvars_sha: str,
                 *frames: warm_ranges.Frames) -> bool:
    """FR-UE-9 "When it runs" for a job that needs these ranges of frames (first and last), by default all."""
    path = Path(path)
    with _lock_for(path):
        data = _read(path)
    if not _current(data, cvars_sha):
        return True
    ranges = _recent(data, map_path, sequence, now())
    return not all(warm_ranges.covers(ranges, part) for part in frames or (warm_ranges.WHOLE,))


def record_success(path, map_path: str, sequence: str, cvars_sha: str,
                   *frames: warm_ranges.Frames) -> None:
    """The cache is warm for these ranges of frames of the pair **now**, by default for the whole sequence.

    A stale list is replaced.

    Failures are logged, never raised."""
    path = Path(path)
    try:
        with _lock_for(path):
            data = _read(path)
            at, known = now(), _current(data, cvars_sha)
            pairs = _others(data, map_path, sequence) if known else []
            ranges = _recent(data, map_path, sequence, at) if known else []
            for part in frames or (warm_ranges.WHOLE,):
                ranges = warm_ranges.add(ranges, part, at)
            pairs.append({'map': map_path, 'sequence': sequence, 'ranges': ranges})
            _write(path, {'warmed': pairs[-MAX_PAIRS:], 'farm_defaults_version': farm_defaults.FARM_DEFAULTS_VERSION,
                          'cvars_sha256': cvars_sha})
    except OSError as exc:
        logger.warning("Could not update the warm-up marker %s: %s", path, exc)


def remove_pair(path, map_path: str, sequence: str) -> None:
    """FR-UE-10 step 1; failures are logged, never raised."""
    path = Path(path)
    try:
        with _lock_for(path):
            data = _read(path)
            if not data:
                return
            _write(path, dict(data, warmed=_others(data, map_path, sequence)))
    except OSError as exc:
        logger.warning("Could not update the warm-up marker %s: %s", path, exc)


def _frames_of(params) -> warm_ranges.Frames:
    piece = params.piece or params.audio
    return warm_ranges.rendered(piece) if piece is not None else (params.frame, params.frame)


def decide(path, params, cvars_sha: str) -> Optional[str]:
    """None when the warm-up can be skipped, else why it runs (logged)."""
    if params.is_pilot:
        return 'pilot (always warms up)'
    if needs_warmup(path, params.map, params.sequence, cvars_sha, _frames_of(params)):
        return (f'not all of its frames warmed in the last {MAX_AGE_SECONDS // 86400} days '
                f'for these farm defaults and CVars')
    return None
