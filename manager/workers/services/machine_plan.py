# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The smart pilot plan of one measurement key (UP-1 to UP-5; per-machine
memory test, FR-MT-P-1).

For key K and a group g: a card vendor (the first four hex digits of a card
kind) on one operating system (#751: the same shot needs a different amount of
memory on each, so a result never serves the other one; a worker that does not
name its system is in no group):

* the **reference** R is, among K's current, not stale ``fits`` records of
  g's cards measured on their own machine (``pilot`` or ``covered``, with a
  shared-memory peak and a known card size), the one with the largest card,
  then the largest result peak, then the lowest pk (UP-3);
* the **lead** pair is, among all eligible online pairs of g whose worker
  reports ``capabilities.shared`` and whose card size is known, the one with
  the largest card, then the lowest worker pk, then kind (UP-4).

:func:`plan_steps` gives each needing pair (no current record, or
``retest_due``; the covered record of the same machine, UP-5 step 1, is the
caller's) one step: a **reference** (``REFERENCE_SHARE_PERCENT`` rule), a
**pilot** (the lead, or a pair that cannot be derived or wait) or a **wait**
for the lead's test (up to ``REFERENCE_WAIT_CAP_SECONDS``, a clock that stands
while the project is paused or its version is on hold, :func:`pause_of`).  A pair
whose next test streams (#732, ``streaming_retry``) always gets a pilot, and nobody
waits for a lead's test that streams: its result never serves another pair.  The
read takes no lock; the caller re-reads it under its locks before it writes anything.
"""

from collections import namedtuple
from datetime import timedelta

from django.utils import timezone

from ..renderers.unreal_machine import (
    FITS, RETEST_DUE, TESTING, current_records, pair_card, pair_card_total, pair_state_case, reports_shared,
)
from ..models.unreal_measurement import STALE_JOB_FAILED, STALE_NO_SPILL_CHECK
from ..models.workers import reported_unreal_system
from .machine_reference import derive_from_reference, fits_share, result_peak
from .streaming_retry import next_test_streams

REFERENCE_SHARE_PERCENT = 60
REFERENCE_WAIT_CAP_SECONDS = 3600
REFERENCE_STEP, PILOT_STEP, WAIT_STEP = 'reference', 'pilot', 'wait'
Step = namedtuple('Step', 'action record lead')
Pause = namedtuple('Pause', 'is_paused pause_changed_at')
_REFERENCE_SOURCES = ('pilot', 'covered')
_NO_REFERENCE_REASONS = (STALE_NO_SPILL_CHECK, STALE_JOB_FAILED)
_FIELDS = (
    'pk', 'worker_id', 'card_kind', 'created_at', 'verdict', 'verdict_source', 'stale_reason', 'peak_mb',
    'job_peak_max_mb', 'shared_peak_mb', 'gpu_total_mb', 'streaming_forced', 'worker__unreal_capabilities',
)


def group(kind, caps):
    """UP-1: ``(vendor, system)`` of a card kind on a worker with ``caps``; ``None`` without a known system.

    The vendor is the kind's first four hex digits.  Only compared for equality.
    """
    system = reported_unreal_system(caps)
    return (kind[:4], system) if system else None


def pair_group(pair):
    """The :func:`group` of a ``(worker, kind)`` pair."""
    worker, kind = pair
    return group(kind, worker.unreal_capabilities)


def is_reference_candidate(row):
    """UP-3: a current record row that can be the reference of its group (current and ``stale`` read by the caller).

    Never a result with texture streaming on (#732): the pair it would serve renders without it.
    """
    return (row['worker_id'] is not None and row['verdict'] == FITS and not row['stale_reason']
            and not row['streaming_forced']
            and row['verdict_source'] in _REFERENCE_SOURCES
            and row['shared_peak_mb'] is not None and bool(row['gpu_total_mb']) and row['peak_mb'] is not None)


def references(rows):
    """``{group: reference row}`` of K's current record rows (UP-3)."""
    best = {}
    for row in sorted(rows, key=lambda row: (-(row['gpu_total_mb'] or 0), -result_peak(row), row['pk'])):
        found = group(row['card_kind'], row['worker__unreal_capabilities'])
        if found is not None and is_reference_candidate(row):
            best.setdefault(found, row)
    return best


def leads(pairs):
    """``{group: (worker, kind)}``: the lead pair of each group among ``pairs`` (UP-4)."""
    sized = [(pair_card_total(worker, kind), worker, kind) for worker, kind in pairs if reports_shared(worker)]
    best = {}
    for size, worker, kind in sorted((item for item in sized if item[0]), key=lambda item: (-item[0], item[1].pk, item[2])):
        found = pair_group((worker, kind))
        if found is not None:
            best.setdefault(found, (worker, kind))
    return best


def key_rows(asset, overrides, target_hash):
    """K's current records as values rows, with their pair state ``_pair_state`` (one query, every worker)."""
    return list(current_records(asset, overrides, target_hash).annotate(_pair_state=pair_state_case()).values(
        *_FIELDS, '_pair_state'))


def with_leads(all_pairs, needing, rows):
    """``needing`` plus each group's lead pair that has no current record and that a waiting pair would wait for.

    A call narrowed to other workers still starts the lead's pilot (UP-5), so the plan does not depend on
    which machine's heartbeat came first.
    """
    refs, lead_of = references(rows), leads(all_pairs)
    have = {(row['worker_id'], row['card_kind']) for row in rows}
    wanted = {(worker.pk, kind) for worker, kind in needing}
    extra = []
    for worker, kind in needing:
        own = pair_group((worker, kind))
        lead = lead_of.get(own)
        if (lead is None or own in refs or lead[0].pk == worker.pk or not reports_shared(worker)
                or not pair_card_total(worker, kind) or (lead[0].pk, lead[1]) in wanted or (lead[0].pk, lead[1]) in have):
            continue
        wanted.add((lead[0].pk, lead[1]))
        extra.append(lead)
    return list(needing) + extra


def waiting_lead(pair, refs, lead_of, rows_by_pair):
    """UP-11: the worker a not-tried ``pair`` waits for (step 4 without its clock), else ``None``.

    ``refs`` and ``lead_of`` are :func:`references` and :func:`leads`; ``rows_by_pair`` the key's current
    record rows by ``(worker pk, kind)``.  The lead is waited for while it has no record yet or is testing
    (a test with texture streaming on excepted, #732).
    """
    worker, kind = pair
    own = pair_group(pair)
    lead = lead_of.get(own)
    if (lead is None or own in refs or lead[0].pk == worker.pk
            or not reports_shared(worker) or not pair_card_total(worker, kind)):
        return None
    lead_row = rows_by_pair.get((lead[0].pk, lead[1]))
    return lead[0] if lead_row is None or _tests_for_others(lead_row) else None


def _tests_for_others(lead_row):
    """Whether the lead's record is a running or queued test whose result can serve other pairs (#732)."""
    return lead_row['_pair_state'] == TESTING and not lead_row['streaming_forced']


def pause_of(project, asset):
    """The :class:`Pause` of a key: its project's own, or the hold of its version (#785), whichever ended last."""
    changes = [at for at in (project.pause_changed_at, asset.card_hold_lifted_at) if at is not None]
    return Pause(project.is_paused or asset.card_hold_since is not None, max(changes, default=None))


def _wait_clock(pause, lead_row):
    """The start of the wait: the lead's record's ``created_at``, or the later end of a pause."""
    return max(lead_row['created_at'], pause.pause_changed_at or lead_row['created_at'])


def _waits(pause, lead_pair, lead_row, steps, now, capped):
    """UP-5 step 4: whether the lead's test is live (a QUEUED or RENDERING pilot, or created in this call) and not too old.

    A lead whose worker is at the open-pilot cap (``capped``, worker pks) gets no pilot in this call.
    """
    step = steps.get((lead_pair[0].pk, lead_pair[1]))
    if step is not None:  # the lead is planned in this call: its pilot (a new record, a fresh wait) or not
        return step.action == PILOT_STEP and lead_pair[0].pk not in capped and not next_test_streams(lead_row)
    if lead_row is None or not _tests_for_others(lead_row):
        return False
    if pause.is_paused:
        return True
    return now - _wait_clock(pause, lead_row) < timedelta(seconds=REFERENCE_WAIT_CAP_SECONDS)


def _step(pause, pair, rows_by_pair, refs, lead_of, steps, now, capped):
    worker, kind = pair
    ref, lead = refs.get(pair_group(pair)), lead_of.get(pair_group(pair))
    own = rows_by_pair.get((worker.pk, kind))
    if next_test_streams(own):
        return Step(PILOT_STEP, None, None)
    size = pair_card_total(worker, kind)
    capable = reports_shared(worker) and bool(size)
    # UP-5 step 2: R is another worker's record on a card at least as big as P's.
    if (ref is not None and capable and ref['worker_id'] != worker.pk and ref['gpu_total_mb'] >= size
            and (own is None or own['stale_reason'] not in _NO_REFERENCE_REASONS)
            and fits_share(result_peak(ref), size, REFERENCE_SHARE_PERCENT)):
        return Step(REFERENCE_STEP, ref, None)
    if lead is not None and (lead[0].pk, lead[1]) == (worker.pk, kind):
        return Step(PILOT_STEP, None, None)
    # A lead on P's own worker could never serve it (step 2 needs another worker's record): P pilots.
    if ref is None and capable and lead is not None and lead[0].pk != worker.pk:
        lead_row = rows_by_pair.get((lead[0].pk, lead[1]))
        if _waits(pause, lead, lead_row, steps, now, capped):
            return Step(WAIT_STEP, None, lead[0])
    return Step(PILOT_STEP, None, None)


def _capped_leads(lead_of):
    """The pks of the lead workers at the open-pilot cap (one query); ``create_pilots`` gives them no pilot."""
    from .machine_tests import MAX_OPEN_PILOTS, open_pilot_counts  # machine_tests imports this module
    counts = open_pilot_counts({lead[0].pk for lead in lead_of.values()}) if lead_of else {}
    return {pk for pk, count in counts.items() if count >= MAX_OPEN_PILOTS}


def plan_steps(pause, rows, all_pairs, needing, now=None):
    """``{(worker pk, kind): Step}`` for the ``needing`` pairs (UP-5 steps 2 to 5; step 1 is the caller's).

    ``rows`` are K's current records (:func:`key_rows`, read after any covered record was written);
    ``all_pairs`` are **all** eligible online pairs of the key's build, whatever workers the call is
    narrowed to; ``pause`` is the key's :func:`pause_of`.  Leads come first, so a pair
    that waits sees whether the lead's pilot is created in this call; a lead at the open-pilot cap
    gets none, so the pair falls to its own pilot (the counts are read here: without locks in
    ``would_write``, under ``lock_workers()`` in the write path).
    """
    now = now or timezone.now()
    refs, lead_of = references(rows), leads(all_pairs)
    capped = _capped_leads(lead_of) if needing else set()
    rows_by_pair = {(row['worker_id'], row['card_kind']): row for row in rows}
    is_lead = {(lead[0].pk, lead[1]) for lead in lead_of.values()}
    steps = {}
    for worker, kind in sorted(needing, key=lambda pair: (pair[0].pk, pair[1]) not in is_lead):
        steps[worker.pk, kind] = _step(pause, (worker, kind), rows_by_pair, refs, lead_of, steps, now, capped)
    return steps


def needing_pairs(all_pairs, workers, rows):
    """The pairs of ``workers`` (``None``: all) with no record or a ``retest_due`` one, plus the leads they wait for.

    ``all_pairs`` are every eligible online pair of the key's build, so the lead of a group is the same
    whichever worker's call this is (UP-4).
    """
    states = {(row['worker_id'], row['card_kind']): row['_pair_state'] for row in rows}
    wanted = None if workers is None else {getattr(worker, 'pk', worker) for worker in workers}
    needing = [(worker, kind) for worker, kind in all_pairs if wanted is None or worker.pk in wanted
               if states.get((worker.pk, kind)) in (None, RETEST_DUE)]
    return with_leads(all_pairs, needing, rows)


def tested_pairs(key, rows, all_pairs, uncovered):
    """UP-5 steps 2 to 5: ``(pairs that get a pilot, derived records)``.

    A pair derives from a reference or waits; a failed derivation gives a pilot.
    """
    project, asset, _target = key
    steps = plan_steps(pause_of(project, asset), rows, all_pairs, uncovered)
    tested, derived = [], []
    for worker, kind in uncovered:
        step = steps[worker.pk, kind]
        if step.action == WAIT_STEP:
            continue
        record = None
        if step.action == REFERENCE_STEP:
            record = derive_from_reference(
                step.record['pk'], key, (worker, kind), pair_card(worker, kind), REFERENCE_SHARE_PERCENT)
        if record is not None:
            derived.append(record)
        else:
            tested.append((worker, kind))
    return tested, derived
