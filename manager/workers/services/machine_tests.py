# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Per-machine memory tests: which (worker, card kind) pairs test a key, and
creating their targeted pilots (Unreal per-machine memory test D2, D4, D5,
D15, FR-MT-R-5, FR-MT-P-1).

**Eligible pair (D5):** an active worker seen within
``WORKER_STALENESS_SECONDS`` that reports the key's engine build and the
manager's share as reachable and has a live card reading, with one of its
``worker_kinds`` (at most four).  A worker with the VRAM override has no
live card reading and is never eligible (D14).

:func:`ensure_machine_tests` serves every eligible pair of a key that
has no current record, or whose current record is ``retest_due``: a
covering result of the same machine and kind gives a derived record
(``machine_coverage``, FR-MT-P-2), else the smart pilot plan (``machine_plan``,
UP-5) gives a reference-derived record (``machine_reference``, UP-6), a
targeted pilot, or nothing yet while the vendor's lead pair tests.  A pair that is
testing, fits, does not fit or failed gets none (a failed pair waits for
the admin retry).  A worker with ``MAX_OPEN_PILOTS`` QUEUED targeted
pilots gets no more; that is logged at WARNING at most once an hour per
worker.  First, while the transaction has not locked the Worker rows yet,
the project's QUEUED pilots that can no longer run are canceled
(``machine_test_cancel``).  The heartbeat sweep is
``machine_sweep.ensure_for_worker`` (D16).

**Locks (D15):** the caller holds ``lock_project``; the pilots to cancel
(Job rows, ``SKIP LOCKED``) come next; then every Worker row is locked
once per transaction in ascending pk order (``worker_locks.lock_workers``,
before any record lock, so several keys in one transaction never lock
workers out of order); the canceled pilots' records; :func:`create_pilot`
then locks the pair's current records (by pk), moves ``current`` to the
new record and inserts the pilot job (``derive`` locks the covering
record together with the pair's records, by pk).  The open-pilot cap is counted after
the Worker locks, so concurrent projects cannot pass it.
"""

import logging
import threading
import time
from datetime import timedelta

from django.db.models import Count, Min
from django.utils import timezone

from ..constants import PILOT_NAME_PREFIX, WORKER_STALENESS_SECONDS, JobPriority, RenderDevice, UnrealKind
from ..constants_sequence import CARD_KIND_KEY
from ..models import Job, JobStatus, UnrealMeasurement, Worker
from ..renderers.unreal_machine import eligible_kinds, live_pilot, pair_state_case, serves_build
from ..renderers.unreal_settings import MAP, OUTPUT_FORMAT, PRESET, SEQUENCE
from .machine_coverage import covering_records, derive, needed_ranges
from .machine_plan import WAIT_STEP, key_rows, needing_pairs, plan_steps, tested_pairs
from .machine_test_cancel import cancel_ineligible_pilots, release_records
from .row_locks import lock_own_rows
from .sethlans_share import configured_share
from .unreal_pilot import locked_project
from ..worker_states import eligible_q
from .worker_locks import lock_workers, workers_locked

logger = logging.getLogger(__name__)

# D5: open (QUEUED) targeted pilots one worker may have.
MAX_OPEN_PILOTS = 20
# D5: the cap WARNING at most once per this many seconds per worker (per process).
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


def eligible_pairs(build, workers=None, within=None):
    """The D5 ``(worker, kind)`` pairs for ``build``, by worker pk then kind.

    ``workers`` narrows them; ``within`` (the pks :func:`lock_workers` locked) too.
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
    return pairs_of(queryset, build, share)


def pairs_of(workers, build, share):
    """The D5 ``(worker, kind)`` pairs of already loaded ``workers`` for ``build`` (activity and age aside)."""
    return [(worker, kind) for worker in workers if serves_build(worker, build, share)
            for kind in eligible_kinds(worker)]


def pair_states(asset, overrides, target_hash, pairs):
    """``{(worker pk, kind): D2 state}`` of the pairs' current records (one query; missing: not tried)."""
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
    stale or superseded QUEUED pilot never shuts a worker out of new tests.
    """
    rows = Job.objects.filter(
        target_worker__in=sorted(worker_pks), status=JobStatus.QUEUED, unreal_kind=UnrealKind.PILOT,
    ).filter(live_pilot()).values('target_worker').annotate(_n=Count('pk')).values_list('target_worker', '_n')
    return dict(rows)


def _queue_position(asset, target_hash, now):
    """``min(now, oldest QUEUED normal job of the key)`` by ``queued_at`` (FR-PM-2 queue position, RT-11)."""
    oldest = Job.objects.filter(
        asset=asset, unreal_kind=UnrealKind.RENDER, status=JobStatus.QUEUED,
        unreal_target_sha256=target_hash,
    ).aggregate(oldest=Min('queued_at'))['oldest']
    return min(now, oldest) if oldest is not None else now


def _make_current(project, asset, target_hash, worker, card_kind):
    """With every Worker row locked, lock the pair's current records by pk and clear their ``current`` (D15)."""
    if worker.pk not in lock_workers():
        return False
    pair = UnrealMeasurement.objects.filter(
        asset=asset, overrides_sha256=project.unreal_overrides_sha256, target_sha256=target_hash,
        worker=worker, card_kind=card_kind, current=True,
    )
    old = list(lock_own_rows(pair).order_by('pk').values_list('pk', flat=True))
    if old:
        UnrealMeasurement.objects.filter(pk__in=old).update(current=False)
    return True


def create_pilot(project, asset, target, *, worker, card_kind, reason, frame=0, remeasure=False):
    """Insert the pair's new current record and its targeted pilot job (FR-MT-R-5).

    Runs in the caller's locked transaction (``lock_project``).  The
    record first (its pk names the job), then the job, then the record's
    ``pilot_job``.  A sequence target's resolution, shot set, draft and
    frames go into the pilot's ``render_settings`` (D8, FR-SR-1), so its
    key equals its pieces' key; ``unreal.card_kind`` names the card kind
    it measures.  Returns ``None`` when the worker row was gone when the
    Worker rows were locked.
    """
    now = timezone.now()
    target_hash = target.sha256()
    if not _make_current(project, asset, target_hash, worker, card_kind):
        return None
    record = UnrealMeasurement.objects.create(
        project=project, asset=asset, overrides_sha256=project.unreal_overrides_sha256,
        target_sha256=target_hash, created_at=now, engine_build=target.engine_build,
        map=target.map, sequence=target.sequence, preset=target.preset, remeasure=remeasure,
        worker=worker, worker_hostname=worker.hostname, card_kind=card_kind, current=True,
        base_target_sha256=target.base_sha256(), measured_ranges=target.rendered_ranges(),
    )
    name = f"{PILOT_NAME_PREFIX}{record.pk}"
    frame = target.pilot_frame(frame)
    position = _queue_position(asset, target_hash, now)
    pilot = Job.objects.create(
        name=name, asset=asset, output_file_pattern=f"//sethlans_pilot/{name}.png",
        engine_build=target.engine_build, unreal_kind=UnrealKind.PILOT, target_worker=worker,
        render_device=RenderDevice.GPU, start_frame=frame, end_frame=frame,
        render_settings={MAP: target.map, SEQUENCE: target.sequence, PRESET: target.preset,
                         OUTPUT_FORMAT: 'PNG', **target.pilot_settings(), CARD_KIND_KEY: card_kind},
        status=JobStatus.QUEUED, submitted_at=position, queued_at=position, priority=JobPriority.URGENT,
    )
    UnrealMeasurement.objects.filter(pk=record.pk).update(pilot_job=pilot)
    record.pilot_job = pilot
    logger.info(
        "Created pilot job %s for Unreal project %s on worker %s, card kind %s (asset %s, target %s %s %s %s, "
        "reason %s).", pilot.pk, project.pk, worker.name, card_kind, asset.pk, target.map, target.sequence,
        target.preset, target.engine_build, reason,
    )
    return record


def create_pilots(project, asset, target, pairs, *, reason, frame=0, remeasured=frozenset()):
    """One :func:`create_pilot` per pair, within the D5 cap of open pilots per worker; the new records.

    ``remeasured`` holds the ``(worker pk, kind)`` pairs measured again by an admin (``remeasure``).
    """
    lock_workers()  # D15, D5: count the cap under the Worker locks
    counts = open_pilot_counts({worker.pk for worker, _kind in pairs})
    records = []
    for worker, kind in pairs:
        if counts.get(worker.pk, 0) >= MAX_OPEN_PILOTS:
            _warn_cap(worker, project, kind)
            continue
        record = create_pilot(project, asset, target, worker=worker, card_kind=kind, reason=reason,
                              frame=frame, remeasure=(worker.pk, kind) in remeasured)
        if record is not None:
            counts[worker.pk] = counts.get(worker.pk, 0) + 1
            records.append(record)
    return records


def _uncovered(asset, overrides, target, needing, key):
    """UP-5 step 1: the pairs a covering result of the same machine does not serve (FR-MT-P-2), after deriving the others."""
    covering = covering_records(asset, overrides, target, needed_ranges(target), needing)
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
    canceled = [] if workers_locked() else cancel_ineligible_pilots(locked)  # D15: Job rows before Workers
    within = lock_workers()
    release_records(canceled)  # D15: records after Workers
    overrides, key = locked.unreal_overrides_sha256, (locked, asset, target)
    all_pairs = eligible_pairs(target.engine_build, within=within)
    rows = key_rows(asset, overrides, target.sha256())
    uncovered, derived = _uncovered(asset, overrides, target, needing_pairs(all_pairs, workers, rows), key)
    if derived:
        rows = key_rows(asset, overrides, target.sha256())
    tested, _derived = tested_pairs(key, rows, all_pairs, uncovered)
    return [record.pilot_job for record in create_pilots(locked, asset, target, tested, reason=reason, frame=frame)]


def would_write(project, asset, target, worker_pk, all_pairs=None):
    """UP-5: whether ``ensure_machine_tests(workers=[worker_pk])`` would write now, read without any lock.

    False for a pair that would only wait, so the heartbeat sweep takes no lock for it; the plan is read
    again under the locks before anything is written.  ``all_pairs`` are the build's eligible pairs when
    the caller already read them (once per build per sweep).
    """
    overrides = project.unreal_overrides_sha256
    if all_pairs is None:
        all_pairs = eligible_pairs(target.engine_build)
    rows = key_rows(asset, overrides, target.sha256())
    needing = needing_pairs(all_pairs, [worker_pk], rows)
    if not needing:
        return False
    if covering_records(asset, overrides, target, needed_ranges(target), needing):
        return True
    return any(step.action != WAIT_STEP for step in plan_steps(project, rows, all_pairs, needing).values())


def ensure_for_worker(worker_id, *, worker=None):
    """The heartbeat sweep for one worker (D16); see ``machine_sweep.ensure_for_worker``."""
    from .machine_sweep import ensure_for_worker as _sweep
    return _sweep(worker_id, worker=worker)
