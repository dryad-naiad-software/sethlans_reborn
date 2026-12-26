# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Retry a failed job on another machine (RT-3, RT-5, RT-7, RT-12).

A worker's ERROR report on a retryable job (``apply_worker_patch`` calls
:func:`record_failure` under the job lock) leaves a :class:`JobFailure` row
and, instead of ERROR, puts the job back in the queue while it has fewer
than ``MAX_RETRIES`` earlier failures and another machine can take it.  The
job is never offered to a machine that failed it (RT-4).  RENDERING to
QUEUED is a manager-side transition here, like a yield; it is not in
``VALID_STATUS_TRANSITIONS``.

**Retryable (RT-1):** Blender jobs of every kind, for every failure; Unreal
``render`` and ``audio`` jobs for a **machine** failure only (RT-12).  An
Unreal **project** failure is ERROR at once.  Pilots and ``shots`` jobs keep
their own handling: their failure row records ``machine`` and the report is
stored as sent.

**Another machine (RT-5):** an eligible worker with no failure row for the
job.  ``available=True`` (the moment of the failure) also needs it online
and not held; ``available=False`` (the sweep: a retry already queued keeps waiting for a machine that is
only offline or held) drops both.
A Blender job also needs the worker to hold a current ``done`` benchmark row of a device the job's
``render_device`` can use (BM-18).  An Unreal job also needs a pair of that worker whose current
record of the job's key is not ``does_not_fit`` and not ``failed``.

**Locks:** Job rows first, then the Worker rows (:func:`lock_workers`) for an
Unreal job; the project branch takes no Worker lock.
"""

import logging

from django.db.models import Exists, OuterRef
from django.utils import timezone

from ..constants import Renderer, UnrealKind
from ..models import FailureKind, JobFailure, JobStatus, UnrealMeasurement, Worker
from ..models.job_failures import MAX_ERROR_LENGTH
from ..renderers.unreal_machine import DOES_NOT_FIT, FAILED, pair_state_case
from ..worker_states import available_q, eligible_q
from . import benchmark_gate
from ..models.unreal_measurement import SOURCE_REFERENCE as REFERENCE
from ..models.unreal_measurement import STALE_JOB_FAILED as JOB_FAILED
from .machine_tests import pairs_of
from .id_slices import id_slices
from .requeue_files import clear_job_files
from .row_locks import lock_own_rows
from .sethlans_share import configured_share
from .worker_locks import lock_workers

logger = logging.getLogger(__name__)

MAX_RETRIES = 2
_RETRYABLE_UNREAL = (UnrealKind.RENDER, UnrealKind.AUDIO)
_LOGGED_VALUE_LENGTH = 40
_NO_MACHINE = "; no other machine is available to retry it on."
_NOT_RETRIED = " (not retried on another machine)."
_RETRY = ". Retry {n} of {max} on another machine."


def failure_kind_of(raw):
    """Normalise a worker-reported ``failure_kind`` (RT-12): only ``'project'`` is ``project``.

    ``None`` and ``'machine'`` are ``machine``; anything else is ``machine`` and logs a
    WARNING with the value cut short.  Never raises, so a status report is never refused for it.
    """
    if raw == FailureKind.PROJECT:
        return FailureKind.PROJECT
    if raw is not None and raw != FailureKind.MACHINE:
        logger.warning("Ignoring unknown failure_kind %.*r from a worker; treated as machine.",
                       _LOGGED_VALUE_LENGTH, raw if isinstance(raw, str) else repr(raw))
    return FailureKind.MACHINE


def clear_failures(job_ids):
    """RT-7: delete the failure rows of the jobs a manual requeue just re-queued (their locked id list)."""
    for chunk in id_slices(job_ids):
        JobFailure.objects.filter(job_id__in=chunk).delete()


def join_names(names):
    """``'A'``, ``'A and B'``, ``'A, B and C'``."""
    names = list(names)
    return names[0] if len(names) <= 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# What the ``requeue/`` action resets; an admin PATCH to QUEUED resets the same fields (RT-7).
_FRESH = {
    'assigned_worker': None, 'started_at': None, 'completed_at': None, 'error_message': '', 'last_output': '',
    'auto_requeue_count': 0, 'is_paused': False,
}


def fresh_start(job, changes):
    """RT-7: the changes of an admin PATCH, made a full requeue when the status becomes QUEUED.

    The failure rows go (the failed machine can claim again) and the fields the ``requeue/`` action
    resets are reset unless the request sent them.  The previous attempt's output file and thumbnail are
    cleared too and their files deleted on commit (#252).  Call on the locked job; returns the changes to save.
    """
    if changes.get('status') != JobStatus.QUEUED:
        return changes
    clear_failures([job.pk])
    return {**_FRESH, **dict.fromkeys(clear_job_files(job)), **changes}


def is_retryable(job):
    """RT-1: whether a failure of ``job`` may send it to another machine."""
    if job.renderer == Renderer.UNREAL:
        return job.unreal_kind in _RETRYABLE_UNREAL
    return True


def _key_target(job):
    """The measurement target of an Unreal job's key: an audio job's is its submission's piece key."""
    if job.unreal_kind == UnrealKind.AUDIO:
        return job.sequence_submission.piece_target_sha256 if job.sequence_submission_id else ''
    return job.unreal_target_sha256


def _states(keys, worker_pks):
    """``{(asset, overrides, target, worker, card kind): pair state}`` of the current records of ``keys`` (one query)."""
    records = UnrealMeasurement.objects.filter(
        asset__in={key[0] for key in keys}, overrides_sha256__in={key[1] for key in keys},
        target_sha256__in={key[2] for key in keys}, current=True, worker__in=sorted(worker_pks),
    ).annotate(_state=pair_state_case())
    return {(r.asset_id, r.overrides_sha256, r.target_sha256, r.worker_id, r.card_kind): r._state for r in records}


def _unreal_survivors(jobs, workers, failed):
    """The ids of Unreal ``jobs`` that a worker of ``workers`` outside ``failed[job]`` can still fit."""
    share = configured_share()
    keys = {job.pk: (job.asset_id, job.asset.project.unreal_overrides_sha256, _key_target(job)) for job in jobs}
    states = _states(keys.values(), [worker.pk for worker in workers])
    found = set()
    for job in jobs:
        usable = [pair for pair in pairs_of(workers, job.engine_build, share) if pair[0].pk not in failed.get(job.pk, ())]
        if any(states.get(keys[job.pk] + (worker.pk, kind)) not in (DOES_NOT_FIT, FAILED) for worker, kind in usable):
            found.add(job.pk)
    return found


def _blender_survivors(jobs, workers, failed):
    """The ids of Blender ``jobs`` that a worker outside ``failed[job]`` with a passed device can still take.

    BM-18's term: the worker must hold a current ``done`` benchmark row of a device the job's
    ``render_device`` can use; one query for every candidate worker.  No Worker lock is taken.
    """
    cleared = benchmark_gate.cleared_by_render_device(workers, {job.render_device for job in jobs})
    return {job.pk for job in jobs if cleared[job.render_device] - failed.get(job.pk, set())}


def _survivors(jobs, available, within=None):
    """The ids of ``jobs`` that still have another machine (RT-5): one query per term for the whole batch."""
    if not jobs:
        return set()
    workers = Worker.objects.filter(available_q(timezone.now()) if available else eligible_q()).order_by('pk')
    if within is not None:
        workers = workers.filter(pk__in=sorted(within))
    failed = {}
    rows = JobFailure.objects.filter(job__in=[job.pk for job in jobs]).values_list('job_id', 'worker_id')
    for job_id, worker_id in rows:
        failed.setdefault(job_id, set()).add(worker_id)
    unreal = [job for job in jobs if job.renderer == Renderer.UNREAL]
    blender = [job for job in jobs if job.renderer != Renderer.UNREAL]
    found = _unreal_survivors(unreal, list(workers), failed) if unreal else set()
    if blender:
        found |= _blender_survivors(blender, list(workers), failed)
    return found


def other_machine_exists_many(jobs, *, available=False):
    """The ids of ``jobs`` that still have another machine, read without locks (the sweep's confirm step)."""
    return _survivors(list(jobs), available)


def other_machine_exists(job, *, available=True):
    """RT-5: whether another machine can take ``job``; call under the job lock.

    An Unreal job locks every Worker row first (Job rows, then Worker rows) and reads the pair
    states under that lock.
    """
    within = None
    if job.renderer == Renderer.UNREAL:
        within = lock_workers()
    return job.pk in _survivors([job], available, within)


def _failed_on(names, error):
    """``Failed on 3 machines: <error>``, or without the colon when the worker sent no error.

    The text names no machine (UR-OW-7): the names stay in the failure rows, which admins read as ``failed_on``.
    """
    error = (error or '').strip()[:MAX_ERROR_LENGTH]
    head = f"Failed on {len(names)} machine{'' if len(names) == 1 else 's'}"
    return f"{head}: {error}" if error else head


def no_machine_message(names, error=''):
    """The ERROR text of a job with no other machine (RT-5): the failure and the cause kept."""
    return _failed_on(names, error) + _NO_MACHINE


def _requeue(job, changes, message, count):
    """RT-3: back to QUEUED at the end of the queue (RT-11), writing only these fields."""
    fields = {
        'status': JobStatus.QUEUED, 'queued_at': timezone.now(), 'assigned_worker': None, 'started_at': None,
        'completed_at': None, 'unreal_memory_report': None, 'error_message': message,
    }
    fields.update({key: changes[key] for key in ('last_output', 'render_time_seconds') if key in changes})
    for field, value in fields.items():
        setattr(job, field, value)
    job.save(update_fields=sorted([*fields, *clear_job_files(job)]))  # #252: the failed attempt's files go
    logger.info("Job %s failed; retry %d of %d on another machine.", job.pk, count, MAX_RETRIES)


def reported_record_pk(job):
    """The pk of the record the job's accepted memory report named, else ``None``.

    Read it before the report is cleared.  The report is the worker's: anything but a whole number is ``None``.
    """
    stored = job.unreal_memory_report
    report = stored.get('report') if isinstance(stored, dict) else None
    pk = report.get('measurement_id') if isinstance(report, dict) else None
    return pk if isinstance(pk, int) and not isinstance(pk, bool) else None


def stale_reference_records(job, worker):
    """RT-3: a machine failure of an Unreal job on a reference-derived record stales that record (``job_failed``).

    The record is the one the job's memory report named, else every current reference-derived record of
    the job's key on ``worker``.  The pair then pilots for itself (UP-5 step 2 is skipped).  Run it after
    ``lock_workers()`` (Job rows, Worker rows, then the records by pk).  Returns the staled pks.
    """
    reported = reported_record_pk(job)
    records = UnrealMeasurement.objects.filter(worker=worker, current=True, verdict_source=REFERENCE)
    if reported is not None:
        records = records.filter(pk=reported)
    else:
        records = records.filter(asset_id=job.asset_id, overrides_sha256=job.asset.project.unreal_overrides_sha256,
                                 target_sha256=_key_target(job))
    pks = list(lock_own_rows(records).order_by('pk').values_list('pk', flat=True))
    if pks:
        UnrealMeasurement.objects.filter(pk__in=pks, current=True, stale_reason='').update(stale_reason=JOB_FAILED)
        logger.info("Job %s failed on worker %s; its reference-derived results %s are re-tested.", job.pk, worker.name, pks)
    return pks


def record_failure(job, worker, changes, failure_kind=None):
    """RT-3: handle a worker's ERROR report on the locked ``job``.

    Returns ``None`` when it saved the job (a retry), else the changes the caller stores: ``changes``
    itself, or a copy with the final ``error_message`` for an ERROR it explains.  ``changes`` is never
    modified (a SQLite lock retry runs the write again with the same dict).  Anything but a status
    ERROR is left alone.
    """
    if changes.get('status') != JobStatus.ERROR:
        return changes
    retryable = is_retryable(job)
    kind = FailureKind.MACHINE
    if retryable and job.renderer == Renderer.UNREAL and failure_kind == FailureKind.PROJECT:
        kind = FailureKind.PROJECT
    if retryable and job.renderer == Renderer.UNREAL and kind == FailureKind.MACHINE:
        lock_workers()  # Job rows, then Workers, then the failure row (a claim holds the Job and waits on a Worker)
        stale_reference_records(job, worker)  # then the records, by pk
    error = (changes.get('error_message') or '')[:MAX_ERROR_LENGTH]
    JobFailure.objects.create(job=job, worker=worker, worker_name=worker.name, kind=kind, error=error)
    if not retryable:
        return changes
    names = list(job.failures.order_by('failed_at', 'pk').values_list('worker_name', flat=True))
    if kind == FailureKind.PROJECT:
        return {**changes, 'error_message': _failed_on([worker.name], error) + _NOT_RETRIED}
    if len(names) > MAX_RETRIES:
        return {**changes, 'error_message': _failed_on(names, error) + ('' if error.strip() else '.')}
    if not other_machine_exists(job):
        return {**changes, 'error_message': no_machine_message(names, error)}
    _requeue(job, changes, _failed_on([worker.name], error) + _RETRY.format(n=len(names), max=MAX_RETRIES), len(names))
    return None


def failed_here_q(worker):
    """RT-4: the ``Exists`` of a failure row of the polled job by ``worker`` (negate it in the poll)."""
    return Exists(JobFailure.objects.filter(job=OuterRef('pk'), worker=worker))
