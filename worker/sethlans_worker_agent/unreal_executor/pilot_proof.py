# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
May a memory test (pilot) report its peak for its card? (FR-GU-4, UL-CARD-6)

The peak decides which cards later renders may use, so more is asked than for a
render: every warm-up and render log says which card Unreal chose, and where the
memory proves the card (Linux), each of these starts had a right sample
(``card_proof``). The weaker proof of a very short start is enough for its
pictures, but such a start was not seen at its peak (#824). The test is then
given back without a result; the card and the project are not at fault.
"""
from sethlans_worker_agent.unreal_executor import card_watch
from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict

NO_ADAPTER_LINE_MESSAGE = ("the Unreal log did not say which graphics card it rendered on, so the measured peak "
                           "cannot be tied to the job's card; the job goes back to the queue.")
PEAK_NOT_SEEN_MESSAGE = ("the {phase} of the memory test was over before enough of Unreal's graphics memory was seen on "
                         "the job's card, so its peak is not known; the job goes back to the queue.")
PHASES = {'warmup': 'warm-up', 'render': 'render'}


def require_adapter_lines(runs, adapter: str) -> None:
    """``LocalConflict`` unless the peak of ``runs`` can be reported for the card."""
    starts = [run for run in runs if run.phase in PHASES]
    if not adapter or any(run.outcome.adapter_chosen is None for run in starts):
        raise LocalConflict('local_conflict', NO_ADAPTER_LINE_MESSAGE)
    for run in starts:
        if run.card_watch is not None and not run.card_watch.memory.right:
            raise LocalConflict('local_conflict', PEAK_NOT_SEEN_MESSAGE.format(phase=PHASES[run.phase]))
    if not card_watch.all_proven(runs):
        raise LocalConflict('local_conflict', NO_ADAPTER_LINE_MESSAGE)
