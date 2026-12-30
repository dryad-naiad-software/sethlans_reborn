# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A pilot's measurement step in ``job_flow.UeFlow`` (Unreal foundation
FR-UE-25; GPU memory reader FR-GU-4,
FR-MT-V-1..3).

``collect(flow, result, prep, run, before)`` runs after a pilot's render
succeeded: UE's chosen adapter name (summary), the rule that every warm-up
and render log names the chosen adapter (``require_adapter_lines``), the
card it rendered on (``pilot.check_card``), the CSV capture, the metrics and
the pilot verdict (``pilot.measure``), the RAM figures, the driver version
(``driver``) and ``shared_peak_mb`` (the largest summed shared usage of
the pilot's own processes on its card over the whole render launch, start-up
included, ``spill.shared_peak``; ``None`` without the shared counter or a
render launch), which becomes the reference of the jobs' spill check.

**Texture streaming switched on** (``flow.force_streaming``, #732). The prep changed the copies of the
preset, but a project that has ``r.TextureStreaming`` at 0 renders without streaming all the same, and the
render log shows it: ``texture_streaming.seen`` is the word the pilot reports (``FlowResult.texture_streaming``;
``unknown`` when the log does not say, #826). The verdict stands either way, with the
reserve ``pilot.measure`` adds to a result that fits.

``after_failure(flow, prep, failure)`` is the second case of the verdict: a pilot whose
warm-up or render launch failed (``JobFailure``) **after a saturated sample**
(``pilot.saturated`` over the launches so far) reports ``does_not_fit``
with the card figures sampled until the failure (no CSV capture: it may be
cut short), and ends DONE like any measured pilot. The same when the failed
launch's log says that Vulkan had no more of the card's memory
(``vulkan_memory``, #778): Unreal ends when a resource finds no place on the
card or in main memory, and no sample may have seen the card full. Without either, for a failure that
did not come from a launch's run (an ``IsolationFailure``: the Zen/ini
guard before a launch, the Zen log check),
for a project this computer refuses (``Refused``, #755), for a card that
stopped answering (``CardStopped``, #756),
or when the figures cannot be tied to the card (no adapter line, no reading
of the card, no sample, an implausible peak), the original failure is raised
again, so the job fails as before.

**Other programs (the contention rule for the pilot).**
Render machines are often everyday computers used while they render (the
desktop on the same card), so normal desktop use must not cost a pilot its
result. ``check_others(flow, runs)``: per sample of every sampled launch
(prep, warm-up, render; the whole launch, start-up included), other
programs' use of the card is the card's ``used`` minus the launch's own Job
Object members' dedicated usage on it (``VramTrace.max_others``, from the
reading's per-pid map; not a sample in which they are gone, #789); its
reference is the same figure in the launch's pre-launch reading (the
runner's ``vram_baseline``; no member runs yet, so it is the card's ``used``
then). ``rise`` is the largest rise over every
checked launch (``others_rise``) and ``margin`` is
``unreal.pilot_others_margin_mb`` (default 512, read at call time;
``unreal.spill_margin_mb`` is the spill margin only). Three bands:

1. ``rise`` unknown or ``<= margin``: the result stands as measured.
2. ``rise > margin`` and the card stayed clear of full: no sample of any
   launch reached the gate's usable line ``floor(total * 0.93)``
   (``pilot.saturated``, the verdict's own test on ``vram_gate.usable_mb``). The
   result stands, erring on the safe side: ``check_others`` returns the
   highest other-programs figure (``pilot_others.top_others``) and
   ``pilot.measure`` adds the part of it that ``peak + baseline`` does not
   already hold (``pilot_others``: other programs' use at a card peak's
   sample, or the baseline under a CSV peak, is already counted) to the
   figure that set the peak before the verdict, so the reported
   ``peak_mb``, ``lower_bound_mb`` and verdict agree and pass the manager's
   checks; an INFO line, and ``pilot_others_added_mb`` in the summary. When
   the adjusted card delta plus the baseline is more than the card's whole
   memory (``gpu.total_mb``; only a card peak carries the addition there),
   it is no credible card figure, the manager would refuse it, and the
   pilot is released as in band 3 (``OVER_CARD_MESSAGE``,
   ``check_over_card``). A CSV peak above the card is reported: the manager
   accepts an over-full CSV peak for ``does_not_fit``.
3. ``rise > margin`` and the card came close to full (a saturated sample):
   the pilot records **no verdict**: ``LocalConflict('local_conflict')``
   releases it (no pilot report; it runs again later), with a WARNING and a
   summary warning.

Checked before the measurement on success, and in ``after_failure`` before
a saturated failure becomes ``does_not_fit``: there the card was full by
definition, so ``rise > margin`` is always band 3 (a card filled by another
program is not the pilot's figure) and ``rise <= margin`` is
``does_not_fit``. A launch without attributed samples (no per-pid map: not
Windows, or a reader without it) or without a pre-launch reading is not
checked; ``pilot_others_rise_mb`` is then empty in the summary.

``driver(flow, render_log)``: the chosen adapter's ``internal:`` driver
version (``driver_log.launch_driver``) from the render launch's log; the
warm-up log is read only when the render log has no adapter lines, and only
a warm-up launched on the render's card (by card key address: every launch
of a flow is on the first launch's card, ``UeFlow._adapter_ctx``, so this
holds by construction and is checked here once more). ``None`` when unknown;
the summary says ``driver_version=unknown`` (``driver_log`` logs the WARNING).
"""
import logging
from typing import Optional, Tuple

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.unreal_executor import (
    card_watch, driver_log, job_memory, output, pilot, pilot_csv, pilot_others, spill,
    texture_streaming, vulkan_launch, vulkan_memory)
from sethlans_worker_agent.unreal_executor.outcomes import (
    CardStopped, IsolationFailure, JobFailure, LocalConflict, Refused)

logger = logging.getLogger(__name__)

NO_ADAPTER_LINE_MESSAGE = ("the Unreal log did not say which graphics card it rendered on, so the measured peak "
                           "cannot be tied to the job's card; the job goes back to the queue.")
_NO_MEASUREMENT = (IsolationFailure, Refused, CardStopped)
UNKNOWN_DRIVER = 'unknown'
VULKAN_SOURCE = 'vulkan'  # driver_source of the summary
OTHERS_MESSAGE = ("other programs' use of the pilot's graphics card rose by {rise} MB during the {phase} (more than "
                  "the {margin} MB margin) and the card came close to full, so the measurement is not the pilot's own; "
                  "it runs again later.")
OTHERS_ADDED_MESSAGE = ("other programs' use of the pilot's graphics card rose by {rise} MB during the {phase} (more "
                        "than the {margin} MB margin) while the card stayed clear of full; the part of their use "
                        "(up to {top} MB) not already in the measurement is added to the pilot's peak.")
OVER_CARD_MESSAGE = ("other programs' use of the pilot's graphics card rose; with {added} MB of it added, the pilot's "
                     "card figure ({card} MB) and baseline ({baseline} MB) are more than the card's {total} MB, so the "
                     "measurement is not the pilot's own; it runs again later.")


def others_rise(runs) -> Optional[Tuple[int, str]]:
    """``(largest rise of other programs' use of the card over its pre-launch figure, phase)``; None unknown."""
    best = None
    for run in runs:
        others = getattr(run.outcome.vram, 'max_others', {})
        for index, value in others.items():
            if run.pre is not None and index in run.pre:
                rise = max(0, value - run.pre[index])
                if best is None or rise > best[0]:
                    best = (rise, run.phase)
    return best


def _release(flow, message: str):
    """Band 3: no verdict; the pilot is released with a WARNING and a summary warning."""
    logger.warning("Pilot job %s records no verdict: %s", flow.params.job_id, message)
    flow.summary.warn(f"pilot_others_rose: {message}"[:300])
    raise LocalConflict('local_conflict', message)


def check_others(flow, runs) -> Optional[int]:
    """The bands: band 2's highest other-programs figure for ``pilot.measure``, ``None`` for band 1.

    Band 3 releases the pilot.
    """
    margin = config_unreal.PILOT_OTHERS_MARGIN_MB  # read at call time (tests and the env override)
    rise = others_rise(runs)
    flow.summary.set('pilot_others_rise_mb', '' if rise is None else rise[0])
    if rise is None or rise[0] <= margin:
        return None
    values = {'rise': rise[0], 'phase': rise[1].replace('warmup', 'warm-up'), 'margin': margin}
    if pilot.saturated(runs):  # the card came close to full: the figure may be another program's
        _release(flow, OTHERS_MESSAGE.format(**values))
    top = pilot_others.top_others(runs)  # known: the rise came from the same checked launches
    logger.info("Pilot job %s: %s", flow.params.job_id, OTHERS_ADDED_MESSAGE.format(top=top, **values))
    return top


def check_over_card(flow, metrics, gpu) -> None:
    """Band 2: a card figure with others' use added that the card could not hold is released as band 3.

    The manager's own bound on ``card_delta_peak_mb + baseline_used_mb`` (#290); a CSV peak above the card
    is an over-full render's figure the manager accepts for ``does_not_fit``, so it is reported.
    """
    if metrics.others_added_mb and metrics.card_delta_peak_mb + metrics.baseline_used_mb > gpu.total_mb:
        _release(flow, OVER_CARD_MESSAGE.format(added=metrics.others_added_mb, card=metrics.card_delta_peak_mb,
                                                baseline=metrics.baseline_used_mb, total=gpu.total_mb))


def require_adapter_lines(runs, adapter: str) -> None:
    """A pilot's peak is tied to its card only when every warm-up and render log says which card UE chose."""
    if not adapter or any(r.outcome.adapter_chosen is None for r in runs if r.phase in ('warmup', 'render')) \
            or not card_watch.all_proven(runs):
        raise LocalConflict('local_conflict', NO_ADAPTER_LINE_MESSAGE)


def _same_card_warmup_log(flow):
    """The last warm-up log launched on the render's card (``flow.warmup_logs``: ``(card key, log)``)."""
    card = key_address(flow.choice.key) if flow.choice is not None else None
    for key, log_path in reversed(getattr(flow, 'warmup_logs', ())):
        if card is not None and key_address(key) == card:
            return log_path
    return None


def driver(flow, render_log) -> Optional[str]:
    """FR-MT-V-1: the render launch's driver version (``None`` unknown); sets the summary values.

    Unreal's Vulkan lines have no version text, so on Linux it is the card map's (``choice.entry``).
    """
    warmup_log = _same_card_warmup_log(flow)
    entry = _entry(flow)
    if entry is not None:
        reading = driver_log.DriverReading(vulkan_launch.driver_text(entry.driver_info), VULKAN_SOURCE)
    elif render_log is not None:
        reading = driver_log.launch_driver(render_log, warmup_log)
    elif warmup_log is not None:  # a pilot whose warm-up failed: no render launch (after_failure)
        reading = driver_log.launch_driver(None, warmup_log)
    else:
        logger.warning("The graphics driver version is unknown (no warm-up or render log); it is reported as null.")
        reading = driver_log.DriverReading(None, None)
    flow.summary.update({'driver_version': reading.version or UNKNOWN_DRIVER, 'driver_source': reading.source or ''})
    return reading.version


def _entry(flow):
    """The job's card in Vulkan's list (Linux), else ``None``."""
    return flow.choice.entry if flow.choice is not None else None


def _adapter(flow, render_log, runs) -> str:
    """UE's name for its chosen adapter: the render log's, else (a failed render) the last warm-up log's.

    On Linux Vulkan's name for the card: the log gives none, only the number, which ``card_watch`` checked.
    """
    if _entry(flow) is not None:
        return _entry(flow).name
    logs = ([render_log] if render_log is not None else []) + [r.log_path for r in reversed(runs) if r.phase == 'warmup']
    for log_path in logs:
        name = pilot.chosen_adapter(log_path)
        if name:
            return name
    return ''


def _note_streaming(flow, result, render_log, pool_mb: Optional[float]) -> None:
    """#732: what a forced pilot rendered with, and the reserve in its peak, in the result and the summary."""
    result.texture_streaming = texture_streaming.seen(render_log)
    reserve = result.metrics.streaming_reserve_mb
    flow.summary.update({'texture_streaming': result.texture_streaming, 'pilot_streaming_reserve_mb': reserve,
                         'pilot_streaming_pool_mb': '' if pool_mb is None else round(pool_mb)})
    logger.info("Pilot job %s ran with texture streaming switched on; the render's log says: %s. Reserve added to "
                "its peak: %s MB.", flow.params.job_id, result.texture_streaming, reserve)


def _measure(flow, result, prep, render_log, csv_peaks: pilot_csv.CsvPeaks, others_top: Optional[int] = None):
    """Metrics, pilot verdict, RAM figures, driver and summary; ``result.card`` is already the checked card."""
    result.metrics = pilot.measure(flow.runner.runs, csv_peaks.local_used_mb, others_top,
                                   streaming_forced=flow.force_streaming)
    check_over_card(flow, result.metrics, result.card)
    result.ram, result.ram_process_commit_peak_mb = job_memory.pilot_ram(flow.runner.runs)
    result.driver_version = driver(flow, render_log)
    result.shared_peak_mb = spill.shared_peak(flow.runner.runs)  # the jobs' reference on this machine
    flow.summary.update(pilot.summary_values(result.metrics, list(prep.pilot_frames), result.adapter, flow.cvars_sha))
    if flow.force_streaming:
        _note_streaming(flow, result, render_log, csv_peaks.streaming_pool_mb)
    return result


def collect(flow, result, prep, run, before):
    """A measured pilot after a successful render: outputs, card, CSV, metrics, verdict, RAM, driver."""
    result.outputs = output.collect_pilot(flow.job.output, flow.params.job_id, prep.pilot_frames)
    result.adapter = _adapter(flow, run.log_path, ())  # UE's name for it, summary only
    require_adapter_lines(flow.runner.runs, result.adapter)
    result.card = pilot.check_card(flow.choice, flow.reading)
    others_top = check_others(flow, flow.runner.runs)  # band 2's figure for the measurement; band 3 releases
    csv_peaks = pilot_csv.collect(run.log_path, flow.config.profile, before, flow.job.logs)
    return _measure(flow, result, prep, run.log_path, csv_peaks, others_top)


def after_failure(flow, prep, failure: JobFailure, result):
    """A launch that failed on a full card is a ``does_not_fit`` measurement; else re-raise.

    An ``IsolationFailure`` (no launch failed: the Zen/ini guard, or the Zen log check), a refusal and a card that
    stopped answering are always re-raised;
    other programs' rise past the margin releases the pilot instead (``check_others``: the card was full,
    so a rise past the margin is always band 3, never band 2).
    """
    runs = flow.runner.runs
    if not flow.params.is_pilot or isinstance(failure, _NO_MEASUREMENT) or not runs:
        raise failure
    runs[-1].memory_ran_out = vulkan_memory.log_says_full(runs[-1].log_path)  # the launch that failed is the last
    if not pilot.saturated(runs):
        raise failure
    check_others(flow, runs)  # band 3: a card filled by other programs is released, never does_not_fit
    renders = [run.log_path for run in runs if run.phase == 'render']
    render_log = renders[-1] if renders else None
    try:
        result.adapter = _adapter(flow, render_log, runs)
        require_adapter_lines(runs, result.adapter)  # the failed launch too: its samples must be the card's
        result.card = pilot.check_card(flow.choice, flow.reading)
        measured = _measure(flow, result, prep, render_log, pilot_csv.CsvPeaks())
    except (JobFailure, LocalConflict) as exc:
        logger.warning("Pilot job %s failed on a full card, but its figures cannot be reported (%s).",
                       flow.params.job_id, exc)
        raise failure from None
    logger.warning("Pilot job %s failed after its card was full (%s); reported as does not fit, lower bound %s MB.",
                   flow.params.job_id, failure, measured.metrics.lower_bound_mb)
    flow.summary.warn(f"pilot_failed_saturated: {failure}"[:300])
    return measured
