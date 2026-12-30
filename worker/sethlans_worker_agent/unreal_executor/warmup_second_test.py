# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The short warm-up of a second memory test (#828).

A project that does not fit a card is tested once more with texture streaming on (#732). The first test's warm-up
has just prepared the whole sequence, and streaming does not change what a warm-up prepares (the warm-up's editor
does not use the preset, and its console variables are the same). Repeating it costs minutes and compiles nothing.

``plan`` gives such a test its own frames only, and then the usual end of a warm-up. It still runs, because the
memory of a warm-up is part of what a memory test measures. It measures its own frames only. A full warm-up can need
more memory at other shots. The result does not hold that, and the manager keeps no figure of the first test. A later
job that warms up in full reports its own peak, and that raises the result.

* Only when this place's mark (``warmup``: same engine build, overlay, farm defaults and console variables, ten days
  at most) covers all that the full warm-up would count for: the whole sequence, or, in one with more shots than fit
  (#806), the same shots. A mark for some frames is not enough. Another place of the computer has its own mark.
* A mark does not name the card or the driver, here as for every other job. The driver's own shader files may then be
  missing, and the frames the test renders are visited in any case.
* After a render that needs a retry the pair's mark is gone: the second attempt is always the full warm-up.
* The short one counts for nothing (``counts_for`` is empty): it writes, renews and shortens no mark.

The summary's ``warmup_second_test`` says which one it was and why.
"""
import logging

from sethlans_worker_agent.unreal_executor import warm_ranges, warmup

logger = logging.getLogger(__name__)

KEY = 'warmup_second_test'
SHORT = 'own frames only (everything was warmed up here before)'
NO_MARK = f'full (not everything was warmed up here in the last {warmup.MAX_AGE_SECONDS // 86400} days)'
RETRY = 'full (the render after the first warm-up needs a second try)'


def _reason(flow, full: warm_ranges.Plan, attempt: int) -> str:
    if attempt > 1:
        return RETRY  # also when the mark could not be removed
    params = flow.params
    if warmup.needs_warmup(flow.marker, params.map, params.sequence, flow.cvars_sha, *full.counts_for):
        return NO_MARK
    return SHORT


def plan(flow, prep, full: warm_ranges.Plan, attempt: int) -> warm_ranges.Plan:
    """``full``, or the short plan for a second memory test that needs no more."""
    if not (flow.params.is_pilot and flow.force_streaming):
        return full
    reason = _reason(flow, full, attempt)
    flow.summary.set(KEY, reason)
    logger.info("Unreal job %s: warm-up of the second memory test: %s.", flow.params.job_id, reason)
    return warm_ranges.Plan((), list(prep.pilot_frames)) if reason == SHORT else full
