# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Per-machine memory tests: which (worker, card kind) pairs test a key, and
creating their targeted pilots (Unreal per-machine memory test,
FR-MT-R-5, FR-MT-P-1).

**Eligible pair:** an active worker seen within
``WORKER_STALENESS_SECONDS`` that reports the key's engine build and the
manager's share as reachable and has a live card reading, with one of its
``worker_kinds`` (at most four).  A worker with the VRAM override has no
live card reading and is never eligible.

:func:`ensure_machine_tests` serves every eligible pair of a key that
has no current record, or whose current record is ``retest_due``: a
covering result of the same machine and kind gives a derived record
(``machine_coverage``, FR-MT-P-2), else the smart pilot plan (``machine_plan``,
UP-5) gives a reference-derived record (``machine_reference``, UP-6), a
targeted pilot, or nothing yet while the vendor's lead pair tests.  A pair whose next test
streams (``streaming_retry``) always gets a pilot.  A pair that is
testing, fits, does not fit or failed gets none (a failed pair waits for
the admin retry).  A worker with ``MAX_OPEN_PILOTS`` QUEUED targeted
pilots gets no more; that is logged at WARNING at most once an hour per
worker.  First, while the transaction has not locked the Worker rows yet,
the project's QUEUED pilots that can no longer run are canceled
(``machine_test_cancel``).  The heartbeat sweep is
``machine_sweep.ensure_for_worker``.

**Locks:** the caller holds ``lock_project``; the pilots to cancel
(Job rows, ``SKIP LOCKED``) come next; then every Worker row is locked
once per transaction in ascending pk order (``worker_locks.lock_workers``,
before any record lock, so several keys in one transaction never lock
workers out of order); the canceled pilots' records; ``machine_pilots.create_pilot``
then locks the pair's current records (by pk), moves ``current`` to the
new record and inserts the pilot job (``derive`` locks the covering
record together with the pair's records, by pk).  The open-pilot cap is counted after
the Worker locks, so concurrent projects cannot pass it.
"""

import logging
import threading
import time
from datetime import timedelta

from django.db.models import Count
from django.utils import timezone

from ..constants import WORKER_STALENESS_SECONDS, UnrealKind
from ..models import Job, JobStatus, UnrealMeasurement, Worker
from ..renderers.unreal_machine import eligible_kinds, live_pilot, pair_state_case, refuses_asset, serves_build
from .machine_coverage import covering_records, derive, needed_ranges
from .machine_pilots import create_pilot
from .machine_plan import WAIT_STEP, key_rows, needing_pairs, pause_of, plan_steps, tested_pairs
from .machine_test_cancel import cancel_ineligible_pilots, release_records
from .sethlans_share import configured_share
from .streaming_retry import next_test_streams
from .unreal_pilot import locked_project
from ..worker_states import eligible_q
from .worker_locks import lock_workers, workers_locked

logger = logging.getLogger(__name__)

# Open (QUEUED) targeted pilots one worker may have.
MAX_OPEN_PILOTS = 20
# The cap WARNING at most once per this many seconds per worker (per process).
CAP_WARNING_SECONDS = 3600
_cap_warned = {}
_cap_warned_lock = threading.Lock()


def _warn_cap(worker, project, kind):
    """Log the open-pilot cap for ``worker`` unless it was logged within the hour."""
    now = time.monotonic()
    with _cap_warned_lock:
        last = _cap_warned.get(worker.pk)
        if last is not None and now - last < CAP_WARNING_SECONDS:
            return
        _cap_warned[worker.pk] = now
    logger.warning(
        "Worker %s already has %d queued memory tests; no pilot for project %s, card kind %s "
        "(logged at most once an hour per worker).", worker.name, MAX_OPEN_PILOTS, project.pk, kind,
    )


def reset_cap_warnings():
    """Forget when the cap was last logged (test helper)."""
    with _cap_warned_lock:
        _cap_warned.clear()


def eligible_pairs(build, workers=None, within=None, *, asset_id):
    """The ``(worker, kind)`` pairs for ``build``, by worker pk then kind.

    ``workers`` narrows them; ``within`` (the pks :func:`lock_workers` locked) too.  A worker that refuses the
    jobs of ``asset_id`` until its restart has none (``None``: the caller leaves those out).
    """
    share = configured_share()
    if not share:
        return []
    cutoff = timezone.now() - timedelta(seconds=WORKER_STALENESS_SECONDS)
    queryset = Worker.objects.filter(eligible_q(), last_seen__gte=cutoff).order_by('pk')
    if within is not None:
        queryset = queryset.filter(pk__in=sorted(within))
    if workers is not None:
        queryset = queryset.filter(pk__in=[getattr(worker, 'pk', worker) for worker in workers])
    return pairs_of(queryset, build, share, asset_id)


def pairs_of(workers, build, share, asset_id):
    """The ``(worker, kind)`` pairs of loaded ``workers`` for ``build`` and an asset (activity and age aside)."""
    return [(worker, kind) for worker in workers
            if serves_build(worker, build, share) and not refuses_asset(worker, asset_id)
            for kind in eligible_kinds(worker)]


def pair_states(asset, overrides, target_hash, pairs):
    """``{(worker pk, kind): pair state}`` of the pairs' current records (one query; missing: not tried)."""
    if not pairs:
        return {}
    records = UnrealMeasurement.objects.filter(
        asset=asset, overrides_sha256=overrides, target_sha256=target_hash, current=True,
        worker__in=sorted({worker.pk for worker, _kind in pairs}),
    ).annotate(_state=pair_state_case())
    return {(worker_id, kind): state for worker_id, kind, state in records.values_list('worker_id', 'card_kind', '_state')}


def open_pilot_counts(worker_pks):
    """``{worker pk: QUEUED live targeted pilots}`` (one query).

    Only pilots that can still run count (current record, current CVars): a
    stale or superseded QUEUED pilot, or one that waits with its held version
    (#785), never shuts a worker out of new tests.
    """
    rows = Job.objects.filter(
        target_worker__in=sorted(worker_pks), status=JobStatus.QUEUED, unreal_kind=UnrealKind.PILOT,
        asset__card_hold_since__isnull=True,
    ).filter(live_pilot()).values('target_worker').annotate(_n=Count('pk')).values_list('target_worker', '_n')
    return dict(rows)


def create_pilots(project, asset, target, pairs, *, reason, frame=0, remeasured=frozenset(),
                  allow_streaming=True):
    """One :func:`create_pilot` per pair, within the open-pilot cap per worker; the new records.

    ``remeasured`` holds the ``(worker pk, kind)`` pairs measured again by an admin (``remeasure``).
    ``allow_streaming`` is False for an admin's ``remeasure``: every pair is then tested without streaming.
    """
    lock_workers()  # count the cap under the Worker locks
    counts = open_pilot_counts({worker.pk for worker, _kind in pairs})
    records = []
    for worker, kind in pairs:
        if counts.get(worker.pk, 0) >= MAX_OPEN_PILOTS:
            _warn_cap(worker, project, kind)
            continue
        record = create_pilot(project, asset, target, worker=worker, card_kind=kind, reason=reason,
                              frame=frame, remeasure=(worker.pk, kind) in remeasured, allow_streaming=allow_streaming)
        if record is not None:
            counts[worker.pk] = counts.get(worker.pk, 0) + 1
            records.append(record)
    return records


def _uncovered(target, needing, key, rows):
    """UP-5 step 1: the pairs a covering result of the same machine does not serve (FR-MT-P-2), after deriving the others.

    A pair whose next test streams is never served by a covering result (#732).  ``rows`` are the key's current records.
    """
    project, asset, _target = key
    streaming = {(row['worker_id'], row['card_kind']) for row in rows if next_test_streams(row)}
    coverable = [(worker, kind) for worker, kind in needing if (worker.pk, kind) not in streaming]
    covering = covering_records(asset, project.unreal_overrides_sha256, target, needed_ranges(target), coverable)
    uncovered = []
    for pair in needing:
        record = covering.get((pair[0].pk, pair[1]))
        if record is None or derive(record, key) is None:
            uncovered.append(pair)
    return uncovered, len(uncovered) < len(needing)


def ensure_machine_tests(project, asset, target, *, reason, frame=0, workers=None):
    """Serve every eligible pair of the key that needs a result (FR-MT-P-1, FR-MT-P-2, UP-5).

    A pair with a covering result gets a derived record; the others follow the smart pilot plan
    (``machine_plan``): a reference-derived record, a targeted pilot within the cap, or nothing yet while
    the vendor's lead tests.  ``workers`` narrows the pairs (the heartbeat sweep passes its own worker);
    the lead of a vendor with needing pairs still gets its pilot.  Returns the new pilot jobs (possibly none).

    Raises:
        ProjectLockMissing: the caller did not take the project lock.
    """
    locked = locked_project(project)
    canceled = [] if workers_locked() else cancel_ineligible_pilots(locked)  # Job rows before Workers
    within = lock_workers()
    release_records(canceled)  # Records after Workers
    overrides, key = locked.unreal_overrides_sha256, (locked, asset, target)
    all_pairs = eligible_pairs(target.engine_build, within=within, asset_id=asset.pk)
    rows = key_rows(asset, overrides, target.sha256())
    uncovered, derived = _uncovered(target, needing_pairs(all_pairs, workers, rows), key, rows)
    if derived:
        rows = key_rows(asset, overrides, target.sha256())
    tested, _derived = tested_pairs(key, rows, all_pairs, uncovered)
    return [record.pilot_job for record in create_pilots(locked, asset, target, tested, reason=reason, frame=frame)]


def would_write(project, asset, target, worker_pk, all_pairs=None):
    """UP-5: whether ``ensure_machine_tests(workers=[worker_pk])`` would write now, read without any lock.

    False for a pair that would only wait, so the heartbeat sweep takes no lock for it; the plan is read
    again under the locks before anything is written.  ``all_pairs`` are the eligible pairs of the build
    and asset when the caller already read them (once per sweep).
    """
    overrides = project.unreal_overrides_sha256
    if all_pairs is None:
        all_pairs = eligible_pairs(target.engine_build, asset_id=asset.pk)
    rows = key_rows(asset, overrides, target.sha256())
    needing = needing_pairs(all_pairs, [worker_pk], rows)
    if not needing:
        return False
    if covering_records(asset, overrides, target, needed_ranges(target), needing):
        return True
    steps = plan_steps(pause_of(project, asset), rows, all_pairs, needing)
    return any(step.action != WAIT_STEP for step in steps.values())


def ensure_for_worker(worker_id, *, worker=None):
    """The heartbeat sweep for one worker; see ``machine_sweep.ensure_for_worker``."""
    from .machine_sweep import ensure_for_worker as _sweep
    return _sweep(worker_id, worker=worker)
