# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A pilot's figures and how they are reported (Unreal foundation FR-UE-25): the
``PilotMetrics`` that ``pilot.measure`` makes, the ``pilot-result/`` body and
the summary values. ``pilot`` passes all of them on.
"""
from dataclasses import dataclass
from typing import Dict, List, Optional

from sethlans_worker_agent import report_limits
from shared.unreal import render_context

PILOT_MAX_SAMPLE_GAP_S = 10.0
PILOT_SUMMARY_MAX_BYTES = 32 * 1024  # JSON size; also the manager's UTF-8 limit on ``summary`` (#260)
FITS, DOES_NOT_FIT = 'fits', 'does_not_fit'


@dataclass(frozen=True)
class PilotMetrics:
    peak_mb: int
    peak_source: str
    card_delta_peak_mb: int
    csv_local_used_peak_mb: Optional[int]
    baseline_used_mb: int
    baseline_drift_mb: int
    peak_phase: str
    gpu_index: int
    max_sample_gap_s: float
    process_peak_mb: Optional[int] = None  # largest memory of the job's own processes on the peak's GPU (summary only)
    verdict: str = FITS                    # 'fits' or 'does_not_fit'
    lower_bound_mb: Optional[int] = None   # peak_mb for does_not_fit, else None
    saturated: bool = False                # a sample reached floor(total * 0.93)
    others_added_mb: int = 0               # band 2: other programs' rise added to the peak's figure
    streaming_reserve_mb: int = 0          # texture streaming switched on: the reserve added to the peak's figure (#732)


def report_body(metrics: PilotMetrics, gpu, *, prep_s: float, warmup_s: float, render_s: float,
                frames: int, engine_build: str, overrides_sha256: str, summary: str, card_kind: str,
                driver_version: Optional[str], game_overrides: str = render_context.UNKNOWN,
                texture_streaming: str = render_context.UNKNOWN, ram: Optional[dict] = None,
                ram_process_commit_peak_mb: Optional[int] = None, shared_machine: bool = False,
                shared_peak_mb: Optional[int] = None, streaming_possible: bool = False) -> dict:
    """The FR-PM-4 ``pilot-result/`` body (strict schema; ``per_shot`` is left empty).

    Per-machine memory test FR-MT-V-3: ``card_kind`` is the kind of the card the pilot rendered on
    (the job's ``unreal.card_kind``); ``driver_version`` the chosen adapter's ``internal:`` driver
    from the render launch's log (``driver_log.launch_driver``), ``None`` when unknown; ``verdict``
    and ``lower_bound_mb`` belong to the pilot verdict (``metrics``); ``shared_peak_mb`` the pilot's largest summed shared
    usage of its own processes on its card over the render launch (``spill.shared_peak``), ``None``
    when unknown (no shared counter, not Windows, or no render launch).

    ``ram``, ``ram_process_commit_peak_mb`` and ``shared_machine`` (per-card FR-PC-RAM-3) are always
    sent: ``ram`` is ``{"prep": {"ws_mb", "commit_mb"}, "warmup": {"ws_mb", "commit_mb", "cold"} | None,
    "render": {"ws_mb", "commit_mb"}}`` or ``None`` when any figure is unknown (``job_memory.pilot_ram``
    over the runner's figures). ``shared_machine`` stays False until the per-card hold.

    ``game_overrides`` and ``texture_streaming`` are the prep's allowlisted words (``queue_prep``,
    FR-GC-4); the manager requires both (FR-GC-8), so they are always sent, ``unknown`` included.

    ``streaming_possible`` (#732): a second test with texture streaming switched on could change how this
    preset renders; always ``False`` from such a second test. ``streaming_reserve_mb`` is the part of
    ``peak_mb`` that was added, not measured (``metrics``); 0 for every other pilot. Both are always sent.

    ``summary`` is tail-bounded to ``PILOT_SUMMARY_MAX_BYTES`` of JSON (#260): 32 KiB of UTF-8 can
    triple as JSON escapes, and the manager rejects request bodies over 128 KiB. A string's UTF-8 size
    is at most its JSON size minus the quotes, so the bounded summary also passes the manager's own
    32 KiB UTF-8 check on ``summary``.
    """
    return {
        'peak_mb': metrics.peak_mb, 'peak_source': metrics.peak_source,
        'card_delta_peak_mb': metrics.card_delta_peak_mb, 'baseline_used_mb': metrics.baseline_used_mb,
        'baseline_drift_mb': metrics.baseline_drift_mb, 'peak_phase': metrics.peak_phase,
        'max_sample_gap_s': min(float(metrics.max_sample_gap_s), PILOT_MAX_SAMPLE_GAP_S),
        'prep_s': round(prep_s, 1), 'warmup_s': round(warmup_s, 1), 'warmup_ran': True,
        'render_s': round(render_s, 1), 'frames': int(frames),
        'seconds_per_frame': round(render_s / frames, 2) if frames else 0.0, 'per_shot': [],
        # The manager matches the GPU to its stored reading by card_key, never by index (FR-GN-5, FR-GH-10).
        'gpu': {'index': gpu.index, 'name': gpu.name, 'total_mb': gpu.total_mb, 'card_key': gpu.card_key},
        'engine_build': engine_build, 'csv_local_used_peak_mb': metrics.csv_local_used_peak_mb,
        'overrides_sha256': overrides_sha256, 'summary': report_limits.bounded_tail(summary, PILOT_SUMMARY_MAX_BYTES),
        'game_overrides': game_overrides, 'texture_streaming': texture_streaming,  # what it ran with (FR-GC-8)
        'ram': ram, 'ram_process_commit_peak_mb': ram_process_commit_peak_mb, 'shared_machine': shared_machine,
        'card_kind': card_kind, 'driver_version': driver_version, 'verdict': metrics.verdict,
        'shared_peak_mb': shared_peak_mb, 'lower_bound_mb': metrics.lower_bound_mb,
        'streaming_possible': streaming_possible, 'streaming_reserve_mb': metrics.streaming_reserve_mb,
    }


def summary_values(metrics: PilotMetrics, frames: List[int], adapter: str, cvars_sha: str) -> Dict[str, object]:
    return {'pilot_frames': len(frames), 'pilot_peak_mb': metrics.peak_mb,
            'pilot_baseline_mb': metrics.baseline_used_mb, 'pilot_peak_source': metrics.peak_source,
            'pilot_card_delta_peak_mb': metrics.card_delta_peak_mb,
            'pilot_csv_peak_mb': '' if metrics.csv_local_used_peak_mb is None else metrics.csv_local_used_peak_mb,
            'pilot_peak_phase': metrics.peak_phase, 'pilot_baseline_drift_mb': metrics.baseline_drift_mb,
            'pilot_max_sample_gap_s': metrics.max_sample_gap_s, 'pilot_adapter': adapter,
            'pilot_process_peak_mb': '' if metrics.process_peak_mb is None else metrics.process_peak_mb,
            'pilot_cvars_sha256': cvars_sha, 'pilot_verdict': metrics.verdict,
            'pilot_lower_bound_mb': '' if metrics.lower_bound_mb is None else metrics.lower_bound_mb,
            'pilot_saturated': 1 if metrics.saturated else 0, 'pilot_others_added_mb': metrics.others_added_mb}
