# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the states of a key's online pairs say about a waiting Unreal job (FR-MT-U-2).

The part of ``machine_rows.MachineCache.memory_note`` that reads no database.
"""

from ..renderers.unreal_machine import FAILED, FITS, NOT_TRIED, RETEST_DUE, TESTING
from ..renderers.unreal_measured import TOO_BIG_NOTE, failed_note

WAITING_NOTE = "Waiting for memory tests on {n} machine(s)."
_WAITING = (TESTING, NOT_TRIED, RETEST_DUE)


def states_note(pairs, project_id):
    """The note for ``pairs``, ``[(worker, its current record as a values row or None)]``; ``None`` when one fits.

    ``WAITING_NOTE`` while any is testing, not tried or ``retest_due`` (``n`` = distinct machines); the
    failed note when the rest include a failed pair, a test that only crashed before one its machine
    refused, because only the crashed one is worth repeating (#795); ``TOO_BIG_NOTE`` when every pair does
    not fit (the fits-nowhere stop then ends the jobs once nothing of the key renders).
    """
    states = [(worker, NOT_TRIED if record is None else record['_pair_state'], record) for worker, record in pairs]
    if any(state == FITS for _worker, state, _record in states):
        return None
    waiting = {worker.pk for worker, state, _record in states if state in _WAITING}
    if waiting:
        return WAITING_NOTE.format(n=len(waiting))
    failed = [record for _worker, state, record in states if state == FAILED]
    if failed:
        shown = min(failed, key=lambda record: record['_refused'])  # the first of the crashed, else of the refused
        return failed_note(shown['_pair_reason'], project_id, refused=shown['_refused'])
    return TOO_BIG_NOTE
