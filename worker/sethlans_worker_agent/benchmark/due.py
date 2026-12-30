# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which devices of this worker are due for a benchmark (BM-1 to BM-3, BM-9, BM-19).

A live device is ``{"device_key", "identity", "settings_sig"}`` (``devices.live_devices``). The settings signature
is one value for the whole worker (any compute settings change makes every device due). It also covers the size
and the samples of the benchmark itself, so a result of another test is never taken for one of this test (#843).

A stored row matches a device when its key, identity and signature are all equal. A device is due when no row
matches, or the matching row is ``failed`` and this process has not run the device yet; not while it is in the
``reported`` set or its back-off. All of that state, the 4xx park and the has-run set are guarded by one lock
(``_lock``, a leaf: nothing is called while it is held).
"""
import hashlib
import json
import logging
import threading
import time
from typing import Dict, FrozenSet, Iterable, List, Optional, Tuple

from sethlans_worker_agent.benchmark import CPU_SAMPLES, GPU_SAMPLES, RESOLUTION

logger = logging.getLogger(__name__)

REPORTED_SECONDS = 600.0  # a reported device waits this long for an answer to list its row (BM-9)
BACKOFF_SECONDS = 600.0   # after a report that got no answer (BM-9)

Triple = Tuple[str, str, str]
_lock = threading.Lock()
_clock = time.monotonic  # injectable (tests)
_rows: List[dict] = []
_epoch: Optional[int] = None
_reported: Dict[Triple, float] = {}
_backoff: Dict[Triple, float] = {}
_parked_4xx: set = set()
_has_run: set = set()
_parked: List[dict] = []
_stale: set = set()  # refused for an old epoch: wait for an answer with a new one (BM-9)
_stuck = False  # a Blender that could not be stopped holds its device: no more benchmarks until a restart


def settings_signature(profile) -> str:
    """BM-2: the SHA-256 hex of the canonical JSON of the compute settings and of the test (cached on the profile)."""
    cached = getattr(profile, '_benchmark_sig', None)
    if cached is not None:
        return cached
    body = {'method': profile.method, 'gpu_mode': profile.gpu_mode, 'cpu_threads': profile.cpu_threads_effective,
            'cards': [[card.key, card.backend] for card in profile.cards],
            'test': [*RESOLUTION, GPU_SAMPLES, CPU_SAMPLES]}
    sig = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()
    object.__setattr__(profile, '_benchmark_sig', sig)  # a frozen dataclass: set once, never changed
    return sig


def live_devices(profile=None) -> List[dict]:
    """The live devices (``devices.live_devices``), here too: the e2e harness (BM-20) asks for them by this name."""
    from sethlans_worker_agent.benchmark import devices
    return devices.live_devices(profile)


def triple_of(item: dict) -> Triple:
    return item['device_key'], item['identity'], item['settings_sig']


def record_answer(rows: List[dict], epoch: Optional[int]) -> None:
    """Keep the answer's rows and epoch; a row that lists a reported device ends its wait; a new epoch resets."""
    with _lock:
        global _rows, _epoch
        if epoch is not None and _epoch is not None and epoch != _epoch:  # "Run again" (BM-15): everything is due
            _reported.clear()
            _backoff.clear()
            _has_run.clear()
            _stale.clear()
        _rows, _epoch = list(rows), epoch if epoch is not None else _epoch
        for row in _rows:
            _reported.pop(triple_of(row), None)


def epoch() -> Optional[int]:
    """The ``benchmark_epoch`` of the last answer that had one; None before (no benchmark starts then)."""
    with _lock:
        return _epoch


def cleared_keys(devices: Iterable[dict]) -> FrozenSet[str]:
    """BM-10: the devices a ``done`` row of the latest answer matches (identity and signature included)."""
    with _lock:
        done = {triple_of(row) for row in _rows if row['status'] == 'done'}
    return frozenset(dev['device_key'] for dev in devices if dev['identity'] and triple_of(dev) in done)


def due_devices(devices: Iterable[dict]) -> List[dict]:
    """BM-3: the devices due now, in the given order (cards by address, then ``cpu``)."""
    now = _clock()
    with _lock:
        failed = {triple_of(row) for row in _rows if row['status'] == 'failed'}
        done = {triple_of(row) for row in _rows if row['status'] == 'done'}
        due = []
        for dev in devices:
            triple = triple_of(dev)
            if triple in done or triple in _stale or (triple in failed and triple in _has_run):
                continue
            if now - _reported.get(triple, -REPORTED_SECONDS) < REPORTED_SECONDS or _backoff.get(triple, 0.0) > now:
                continue
            due.append(dev)
        return due


def mark_started(device: dict) -> None:
    with _lock:
        _has_run.add(triple_of(device))


def note_outcome(device: dict, outcome: str, run_epoch: Optional[int] = None) -> None:
    """BM-9: what the report came to. ``outcome``: reported, stale, rejected, unsent or dropped (nothing sent).

    ``run_epoch`` is the epoch the run started from. A ``stale`` device waits for an answer with a new epoch
    (when one is already known, it is due again at once): the old epoch would only be refused again.
    """
    triple, now = triple_of(device), _clock()
    with _lock:
        if outcome == 'reported':
            _reported[triple] = now
        elif outcome == 'unsent':
            _backoff[triple] = now + BACKOFF_SECONDS
        elif outcome == 'rejected':
            _parked_4xx.add(triple)
        else:  # stale: due again with a new epoch; dropped: a run cut short is not a result
            _has_run.discard(triple)
            if outcome == 'stale' and run_epoch is not None and run_epoch == _epoch:
                _stale.add(triple)
    if outcome == 'rejected':
        logger.error("The manager refused the benchmark report of %s; it is not run again until a restart or a "
                     "change of hardware or settings.", device['device_key'])


def set_stuck() -> None:
    """A benchmark's Blender could not be stopped: its device stays held and no benchmark runs until a restart."""
    global _stuck
    with _lock:
        _stuck = True
    logger.error("A benchmark's Blender could not be stopped; its device stays held and no benchmark runs "
                 "again until the worker is restarted.")


def is_stuck() -> bool:
    with _lock:
        return _stuck


def is_parked_4xx(device: dict) -> bool:
    with _lock:
        return triple_of(device) in _parked_4xx


def set_parked(parked: List[dict]) -> None:
    """The devices due but not run, with the reason, for the worker page (BM-3a)."""
    with _lock:
        _parked[:] = parked


def parked_snapshot() -> List[dict]:
    with _lock:
        return [dict(entry) for entry in _parked]


def reset_for_tests() -> None:
    global _rows, _epoch, _stuck
    with _lock:
        _rows, _epoch, _stuck = [], None, False
        for state in (_reported, _backoff, _parked_4xx, _has_run, _parked, _stale):
            state.clear()
