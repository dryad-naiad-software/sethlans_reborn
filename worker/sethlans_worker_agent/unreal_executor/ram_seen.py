# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The main memory real Unreal launches used, for the RAM gate's next need (#803).

The memory test renders a few frames of each shot, and a first memory test has no figure at all, so a
job can use more than the need it was admitted with. ``note(params, gate, runs)`` keeps the largest
figure per phase of a job's launches, also of a job that was stopped; ``figures(params, gate)`` gives
them back to ``job_ram.need``.

They are kept under the memory result the gate chose when that result has RAM figures (a new memory test
is a new result and starts afresh), else under the job. Kept in memory only, for the last ``MAX_ENTRIES``.
"""
import threading
from typing import Dict, Iterable, Mapping, Tuple

from sethlans_worker_agent.unreal_executor.job_ram import PhaseRam

MAX_ENTRIES = 500

_lock = threading.Lock()  # leaf lock
_seen: Dict[Tuple[str, int], Dict[str, PhaseRam]] = {}


def _key(params, gate) -> Tuple[str, int]:
    result = getattr(gate, 'result', None)
    if result is not None and result.ram is not None:
        return 'result', result.measurement_id
    return 'job', params.job_id


def _raise(figures: Dict[str, PhaseRam], phase: str, ws_mb: int, commit_mb: int) -> None:
    before = figures.get(phase, PhaseRam(0, 0))
    figures[phase] = PhaseRam(max(before.ws_mb, ws_mb), max(before.commit_mb, commit_mb))


def note(params, gate, runs: Iterable) -> None:
    """Keep the largest figures of ``runs`` (``phases.PhaseRun``); an unknown one counts as nothing seen."""
    measured = [(run.phase, run.outcome.ram) for run in runs if run.outcome.ram is not None]
    if not measured:
        return
    key = _key(params, gate)
    with _lock:
        known = _seen.pop(key, {})  # put back as the newest
        for phase, ram in measured:
            _raise(known, phase, ram.ws_mb or 0, ram.commit_mb or 0)
        _seen[key] = known
        while len(_seen) > MAX_ENTRIES:
            del _seen[next(iter(_seen))]


def figures(params, gate) -> Mapping[str, PhaseRam]:
    """The largest figures seen, by phase; empty when none."""
    with _lock:
        return dict(_seen.get(_key(params, gate), {}))


def reset_for_tests() -> None:
    """Forget every figure (test isolation only)."""
    with _lock:
        _seen.clear()
