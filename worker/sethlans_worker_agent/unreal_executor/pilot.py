# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pilot render metrics, worker side (Unreal foundation FR-UE-25;
Dom R3-1..4, Conc R3-M7, R3-L6, Sec R3-F1).

``PILOT_CSV_CAPTURE_FRAMES`` is a frame count far above any pilot's
length, so the CSV capture never ends before UE quits; what the file then
lacks is in ``pilot_csv``.

``measure(runs, csv_peak)`` turns the card samples of every pilot phase
into the measurement. Every trace holds the job's card only
(FR-GU-11: ``phases`` cuts each reading to it), so every rule below sees
that card alone:

* **per-phase baselines**: ``baseline(phase, gpu) = min(pre-launch reading,
  post-exit reading)``;
* ``card_delta_peak_mb`` = max over phases, GPUs and samples of ``used -
  baseline`` (>= 0), with its phase, GPU and baseline; ``baseline_drift_mb``
  = the largest ``|pre - post|``;
* ``peak_mb = max(card_delta_peak_mb, csv_local_used_peak_mb or 0)``,
  ``peak_source`` the larger (``card`` on a tie);
* ``process_peak_mb``: the largest memory of the job's own Job Object
  members on the peak's GPU (``VramTrace.max_job``, render per card
  FR-PC-ATT-2; summary ``pilot_process_peak_mb`` only, never reported).

**Other programs' use** (band 2; ``pilot_flow.check_others``
decides it): ``measure(runs, csv_peak, others_top_mb)`` adds the part of
the highest other-programs figure that ``peak + baseline`` does not already
hold (``pilot_others.added``) to the figure that set the peak
(``pilot_others.with_others``), so ``peak_mb = max(card_delta_peak_mb,
csv_local_used_peak_mb)`` and ``peak_source`` still hold (the manager checks
both); the verdict below and ``lower_bound_mb`` follow from that adjusted
peak. ``others_added_mb`` is in the summary only (``pilot_others_added_mb``).
The implausible-peak rule sees the peak before the addition.

**Texture streaming switched on** (``streaming_forced``, #732): a result that
fits gets ``texture_streaming.reserve_mb`` on the figure that set the peak, the
same way, and the verdict is taken again with it. It is reported in
``streaming_reserve_mb``, never in ``others_added_mb``: it is not another
program's use. A result that does not fit anyway stays as measured.

**Verdict** (FR-MT-V-2), never a rejection:
``does_not_fit`` when any sample of the card reached ``floor(total * 0.93)``
(``saturated``; also a launch that ended on Vulkan for want of the card's memory,
``PhaseRun.memory_ran_out``, #778) **or** ``peak_mb + baseline_used_mb > floor(total * 0.93)``
(``vram_gate.fits_result`` with the baseline as ``used``, the gate's own
figure), else ``fits``; ``lower_bound_mb`` = ``peak_mb`` for
``does_not_fit``, ``None`` for ``fits``. The pilot ends DONE either way.

Rejections: an implausible peak (< ``MIN_PLAUSIBLE_PEAK_MB``) ->
``JobFailure``; no sample at all, freed memory (a sample more than
``PILOT_BASELINE_DROP_MB`` below the phase baseline) or a sampling gap
(> ``PILOT_MAX_SAMPLE_GAP_S``) -> ``LocalConflict('local_conflict')``.
After a saturated sample the freed-memory and gap rules do not apply and a
phase without samples is left out: the card was full, so another program's
memory being evicted or a stall is expected, and the figure is a lower
bound anyway.

``check_card(choice, reading)`` (FR-GU-4): the card the launch rendered on
(``adapter_choice.Choice.key``) must be in the GPU memory reading, by card
key; the launch check of UE's chosen index and ids is ``adapter_log``'s.
``chosen_adapter(log)`` reads UE's name for the D3D12 adapter it chose
(5.8.4 ``D3D12RHI/Private/Windows/WindowsD3D12Device.cpp``: ``:873``
"Found D3D12 adapter %u: %ls (VendorId: ..." and ``:942`` "Chosen D3D12
Adapter Id = %u"), for the ``pilot_adapter`` summary value only.
"""
import re
from typing import Dict, Optional, Sequence, Tuple

from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.unreal_executor import pilot_others, texture_streaming
from sethlans_worker_agent.unreal_executor.log_tail import iter_log_lines
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure, LocalConflict
from sethlans_worker_agent.unreal_executor.pilot_report import (
    DOES_NOT_FIT, FITS, PILOT_MAX_SAMPLE_GAP_S, PILOT_SUMMARY_MAX_BYTES, PilotMetrics, report_body, summary_values)
from shared.unreal import vram_gate

__all__ = ['DOES_NOT_FIT', 'FITS', 'PILOT_SUMMARY_MAX_BYTES', 'PilotMetrics', 'chosen_adapter', 'check_card', 'measure',
           'report_body', 'saturated', 'summary_values']

PILOT_CSV_CAPTURE_FRAMES = 5000000
PILOT_CSV_FLAGS = (f"-csvCaptureFrames={PILOT_CSV_CAPTURE_FRAMES}", "-csvGpuStats")
PILOT_BASELINE_DROP_MB = 512
MIN_PLAUSIBLE_PEAK_MB = vram_gate.MIN_PLAUSIBLE_PEAK_MB

# Anchored to the line start (UE's optional "[time][frame]" prefix) with bounded digits, so a project ini
# value that UE echoes inside another line ("LogConfig: Set CVar [[...]]") does not match.
_UE_PREFIX = r'^(?:\[[^\]]*\]\[\s*\d+\])?'
FOUND_ADAPTER = re.compile(_UE_PREFIX + r'LogD3D12RHI: Found D3D12 adapter ([0-9]{1,2}): (.{1,200}?) '
                           r'\(VendorId: ([0-9a-fA-F]{1,4})(?:, DeviceId: ([0-9a-fA-F]{1,4}))?', re.ASCII)
CHOSEN_ADAPTER = re.compile(_UE_PREFIX + r'LogD3D12RHI: Chosen D3D12 Adapter Id = ([0-9]{1,2})\s*$', re.ASCII)
FOUND_REVISION = re.compile(r', Revision: ([0-9a-fA-F]{1,4})', re.ASCII)
FREED_MESSAGE = "GPU memory was freed by another program during the pilot; the measurement is unreliable."
GAP_MESSAGE = "GPU memory sampling stalled for {n} s during the pilot; the measurement is unreliable."


def _process_peak(runs: Sequence, index: int) -> Optional[int]:
    values = [getattr(run.outcome.vram, 'max_job', {}).get(index) for run in runs]
    values = [value for value in values if value is not None]
    return max(values) if values else None


def _baselines(run) -> Dict[int, int]:
    pre, post = run.pre or {}, run.post or {}
    out = {}
    for index in set(pre) | set(post):
        values = [v for v in (pre.get(index), post.get(index)) if v is not None]
        out[index] = min(values)
    return out


def _check_saturation(run) -> bool:
    """A sample of the run's card reached ``floor(total * 0.93)`` (the shared line)."""
    trace = run.outcome.vram
    for index, used in trace.max_used.items():
        total = trace.total.get(index)
        if total and used >= vram_gate.usable_mb(total, 0):
            return True
    return False


def saturated(runs: Sequence) -> bool:
    """Any sample of any phase reached its card's 93% line, or a launch ended because the card had no memory left."""
    return any(getattr(run, 'memory_ran_out', False) or _check_saturation(run) for run in runs)


def _check_reliable(run, baselines: Dict[int, int], full: bool) -> Optional[float]:
    """The run's largest sampling gap; ``None`` (left out) for a run without samples after saturation."""
    trace = run.outcome.vram
    if run.pre is None or trace.samples == 0:
        if full:
            return None
        raise LocalConflict('local_conflict', GAP_MESSAGE.format(n=int(run.outcome.wall_s)))
    if full:
        return trace.max_gap_s
    for index, low in trace.min_used.items():
        if index in baselines and low < baselines[index] - PILOT_BASELINE_DROP_MB:
            raise LocalConflict('local_conflict', FREED_MESSAGE)
    if trace.max_gap_s > PILOT_MAX_SAMPLE_GAP_S:
        raise LocalConflict('local_conflict', GAP_MESSAGE.format(n=int(trace.max_gap_s)))
    return trace.max_gap_s


def _verdict(full: bool, peak: int, baseline: int, total: Optional[int]) -> Tuple[str, Optional[int]]:
    """``(verdict, lower_bound_mb)``; ``does_not_fit`` on a saturated sample or past the line."""
    over = total is not None and not vram_gate.fits_result(peak, total, baseline)
    return (DOES_NOT_FIT, peak) if full or over else (FITS, None)


def _streaming_reserve(full: bool, peak: int, baseline: int, total: Optional[int]) -> int:
    """A forced pilot's reserve; 0 when the result does not fit without it."""
    if _verdict(full, peak, baseline, total)[0] != FITS:
        return 0
    return texture_streaming.reserve_mb(peak, baseline, total)


def measure(runs: Sequence, csv_peak_mb: Optional[int], others_top_mb: Optional[int] = None,
            streaming_forced: bool = False) -> PilotMetrics:
    """FR-UE-25 "Peak metric", its rejection rules and the pilot verdict over every pilot phase.

    ``others_top_mb`` (band 2; ``None`` otherwise): the highest other-programs figure; the part of it not
    already in ``peak + baseline`` is added to the figure that set the peak before the verdict.
    ``streaming_forced`` (#732): the pilot rendered with texture streaming switched on.
    """
    best = None  # (delta, phase, gpu, baseline, total, run)
    drift, gap = 0, 0.0
    full = saturated(runs)
    for run in runs:
        baselines = _baselines(run)
        run_gap = _check_reliable(run, baselines, full)
        if run_gap is None:
            continue
        gap = max(gap, run_gap)
        for index in set(run.pre or {}) & set(run.post or {}):
            drift = max(drift, abs(run.pre[index] - run.post[index]))
        for index, used in run.outcome.vram.max_used.items():
            delta = max(0, used - baselines.get(index, used))
            if best is None or delta > best[0]:
                best = (delta, run.phase, index, baselines.get(index, used), run.outcome.vram.total.get(index), run)
    if best is None:
        raise LocalConflict('local_conflict', GAP_MESSAGE.format(n=0))
    card, phase, index, baseline, total, peak_run = best
    measured = max(card, csv_peak_mb or 0)  # the plausibility rule sees the peak before any addition
    if measured < MIN_PLAUSIBLE_PEAK_MB:
        raise JobFailure(f"Pilot render failed: implausible GPU memory peak ({measured} MB).")
    added = pilot_others.added(others_top_mb, card, csv_peak_mb, baseline, peak_run, index)
    card, csv = pilot_others.with_others(card, csv_peak_mb, added)
    reserve = _streaming_reserve(full, max(card, csv or 0), baseline, total) if streaming_forced else 0
    card, csv = pilot_others.with_others(card, csv, reserve)
    peak = max(card, csv or 0)
    source = 'csv' if (csv or 0) > card else 'card'
    verdict, lower_bound = _verdict(full, peak, baseline, total)
    return PilotMetrics(peak_mb=peak, peak_source=source, card_delta_peak_mb=card, csv_local_used_peak_mb=csv,
                        baseline_used_mb=baseline, baseline_drift_mb=drift, peak_phase=phase, gpu_index=index,
                        max_sample_gap_s=round(gap, 2), process_peak_mb=_process_peak(runs, index),
                        verdict=verdict, lower_bound_mb=lower_bound, saturated=full, others_added_mb=added,
                        streaming_reserve_mb=reserve)


def chosen_adapter(log_path) -> Optional[str]:
    """The name of the D3D12 adapter UE chose, or None when the log does not say."""
    found: Dict[str, str] = {}
    chosen = None
    for line in iter_log_lines(log_path):
        match = FOUND_ADAPTER.search(line)
        if match:
            found.setdefault(match.group(1), match.group(2).strip())
            continue
        match = CHOSEN_ADAPTER.search(line)
        if match and chosen is None:
            chosen = match.group(1)
    return found.get(chosen) if chosen is not None else None


def check_card(choice, reading):
    """FR-GU-4: the reading's card whose key is the launch's card (``choice.key``); ``JobFailure`` otherwise."""
    key = choice.key if choice is not None else None
    address = key_address(key)
    for gpu in reading.gpus if reading is not None and address is not None else ():
        if key_address(gpu.card_key) == address:
            return gpu
    raise JobFailure(f"Pilot render failed: the card Unreal rendered on ({key or 'unknown'}) is not in the GPU "
                     "memory reading.")
