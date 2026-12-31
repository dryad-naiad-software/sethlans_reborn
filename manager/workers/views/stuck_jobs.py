# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Stuck job detection and automatic requeue logic.

Called from heartbeat processing to detect RENDERING jobs assigned to
offline workers and either requeue them or mark them as ERROR after
exceeding the maximum auto-requeue attempts.
"""

import logging
import threading
import time
from datetime import timedelta

from django.db import DatabaseError, OperationalError, transaction
from django.utils import timezone

from ..constants import WORKER_STALENESS_SECONDS
from ..models import Job, JobStatus, RecordResult
from ..services.lock_retry import is_lock_error
from ..services.render_records import record_exits
from ..services.requeue_files import clear_job_files
from ..services.row_locks import lock_own_rows
from ..services.worker_watch_state import watch_started_at

logger = logging.getLogger(__name__)

_MAX_AUTO_REQUEUE = 3
_STUCK_CHECK_INTERVAL = 30  # seconds
_last_stuck_check = 0.0  # module-level monotonic timestamp
# Phase 4: guard ``_last_stuck_check`` for threaded Waitress.  Two
# concurrent heartbeats could otherwise both observe an old timestamp,
# both pass the debounce gate, and both run the (expensive) stuck-job
# scan in parallel.  A single ``threading.Lock`` is sufficient — the
# check fires at most once per ``_STUCK_CHECK_INTERVAL`` seconds so lock
# contention is negligible.
_last_stuck_check_lock = threading.Lock()

_REAPER_MESSAGE = 'Auto-requeued: assigned worker went offline'


def requeue_or_fail(job, requeue_message):
    """Requeue *job*, or mark it ERROR once it exceeds the requeue limit.

    Shared by the stuck-job reaper and the renderer requeue paths (spec
    FR-RT-13).  Call on a row the caller locked inside its own
    ``transaction.atomic()`` block, after re-checking it.

    * ``auto_requeue_count`` is incremented.
    * Above ``_MAX_AUTO_REQUEUE``: ERROR, ``completed_at`` set and the
      ``"Max auto-requeue attempts exceeded (3)"`` message.
    * Otherwise QUEUED, with ``assigned_worker``, ``started_at`` and
      ``completed_at`` cleared and ``error_message = requeue_message``.
      ``last_output`` is kept.  The previous attempt's ``output_file`` and
      ``thumbnail`` are cleared and their files deleted on commit (#252).

    Returns:
        The job's new status (``JobStatus.QUEUED`` or ``JobStatus.ERROR``).

    Raises:
        RuntimeError: called outside an atomic block (the row cannot be
            locked there).
    """
    # The job's own connection: the row lock lives there, not on 'default'
    # if the job was loaded through another alias.
    using = getattr(job._state, 'db', None) or 'default'
    if not transaction.get_connection(using=using).in_atomic_block:
        raise RuntimeError("requeue_or_fail must run inside transaction.atomic()")
    job.auto_requeue_count += 1
    failed = job.auto_requeue_count > _MAX_AUTO_REQUEUE
    record_exits(job.pk, RecordResult.FAILED if failed else RecordResult.HANDED_BACK)
    if failed:
        job.status = JobStatus.ERROR
        job.completed_at = timezone.now()
        job.error_message = (
            f'Max auto-requeue attempts exceeded '
            f'({_MAX_AUTO_REQUEUE})'
        )
        job.save(update_fields=[
            'status', 'completed_at', 'error_message',
            'auto_requeue_count',
        ])
    else:
        job.status = JobStatus.QUEUED
        job.assigned_worker = None
        job.started_at = None
        job.completed_at = None
        job.error_message = requeue_message
        job.unreal_memory_report = None
        job.save(update_fields=[
            'status', 'assigned_worker', 'started_at',
            'completed_at', 'error_message',
            'auto_requeue_count', 'unreal_memory_report',
            *clear_job_files(job),
        ])
    return job.status


def requeue_uncounted(job, message, extra_fields=()):
    """Put *job* back in the queue without counting it as a failure.

    The caller holds the row lock inside its own ``transaction.atomic()``
    and has re-checked the job.  Neither ``auto_requeue_count`` nor
    ``yield_requeue_count`` is raised here: the yield path and a release for
    a worker's normal stop (#695) raise the second one before calling and
    name it in *extra_fields*; a Disable or Remove (worker management
    WM-ADM-3) raises none.  ``last_output`` is kept; the output file and
    thumbnail are cleared and deleted on commit (#252).

    Returns:
        ``JobStatus.QUEUED``.

    Raises:
        RuntimeError: called outside an atomic block.
    """
    using = getattr(job._state, 'db', None) or 'default'
    if not transaction.get_connection(using=using).in_atomic_block:
        raise RuntimeError("requeue_uncounted must run inside transaction.atomic()")
    record_exits(job.pk, RecordResult.HANDED_BACK,
                 seconds=job.render_time_seconds if 'render_time_seconds' in extra_fields else None)
    job.status = JobStatus.QUEUED
    job.assigned_worker = None
    job.started_at = None
    job.error_message = message
    job.unreal_memory_report = None
    job.save(update_fields=[
        'status', 'assigned_worker', 'started_at', 'error_message', 'unreal_memory_report', *extra_fields,
        *clear_job_files(job),
    ])
    return job.status


def requeue_stuck_jobs():
    """Requeue RENDERING jobs assigned to offline workers.

    Debounced: runs at most once per _STUCK_CHECK_INTERVAL seconds.
    While the worker watch runs, a worker counts as offline only when both
    its ``last_seen`` and the watch's start are older than the staleness.
    Uses select_for_update per job row with re-checks after locking
    to prevent races with concurrent job completion or worker recovery.

    Returns:
        Number of jobs requeued or marked as ERROR.
    """
    global _last_stuck_check
    now_mono = time.monotonic()
    # Acquire the debounce lock for the check-and-swap.  Two threads
    # cannot both observe a stale ``_last_stuck_check`` and then each
    # update it — exactly one wins the gate per interval.
    with _last_stuck_check_lock:
        if now_mono - _last_stuck_check < _STUCK_CHECK_INTERVAL:
            return 0
        _last_stuck_check = now_mono

    return reap_stale_jobs(timezone.now() - timedelta(seconds=WORKER_STALENESS_SECONDS))


def reap_stale_jobs(stale_threshold):
    """Requeue RENDERING jobs of workers silent since ``stale_threshold``; return how many were handled.

    Not debounced: the heartbeat's :func:`requeue_stuck_jobs` and the worker
    watch's tick (every 30 s) both call it.  While the watch runs, staleness
    counts from ``max(last_seen, watch_started_at)`` (WM-AL-2): inside the
    restart grace nothing is requeued.  Each job is re-checked under its own
    Job lock (``last_seen`` again), so a worker that came back keeps its job.
    """
    started_at = watch_started_at()
    if started_at is not None and started_at >= stale_threshold:
        return 0
    stuck_jobs = Job.objects.filter(
        status=JobStatus.RENDERING,
        assigned_worker__last_seen__lt=stale_threshold,
    ).select_related('assigned_worker')

    count = 0
    for job_snapshot in stuck_jobs:
        job_pk = job_snapshot.pk
        try:
            if _reap_one(job_pk, stale_threshold):
                count += 1
        except Job.DoesNotExist:
            continue
        except DatabaseError as exc:
            # Issue #225: a database error on one job must not fail the heartbeat or the watch
            # tick that called it.  A lock error ends the pass (every further job could wait
            # the whole busy_timeout too); any other error skips only this job.  Either way
            # the job stays RENDERING and is retried on the next pass.
            if isinstance(exc, OperationalError) and is_lock_error(exc):
                logger.warning(
                    "Stuck-job reaper: database locked on job %s; "
                    "ending this pass.", job_pk, exc_info=True,
                )
                break
            logger.warning(
                "Stuck-job reaper: database error on job %s; "
                "skipping it until the next pass.",
                job_pk, exc_info=True,
            )
    return count


def _reap_one(job_pk, stale_threshold):
    """Requeue or fail one stuck job in its own transaction.

    Returns ``True`` when the job was requeued or marked ERROR, ``False``
    when the re-checks under the lock show it is no longer stuck.
    """
    with transaction.atomic():
        # Lock only the job row: assigned_worker is nullable, and
        # PostgreSQL rejects FOR UPDATE on an outer join (#216).
        job = lock_own_rows(
            Job.objects, 'assigned_worker',
        ).get(pk=job_pk)

        # Re-check: job may have completed between filter and lock
        if job.status != JobStatus.RENDERING:
            return False

        # Re-check: worker may have recovered
        if (job.assigned_worker
                and job.assigned_worker.last_seen >= stale_threshold):
            return False

        worker_hostname = (
            job.assigned_worker.name
            if job.assigned_worker else 'unknown'
        )
        if requeue_or_fail(job, _REAPER_MESSAGE) == JobStatus.ERROR:
            logger.info(
                "Stuck job '%s' (ID: %s) exceeded max "
                "auto-requeue (%d). Set to ERROR. "
                "Worker: '%s'.",
                job.name, job.pk,
                _MAX_AUTO_REQUEUE, worker_hostname,
            )
        else:
            logger.info(
                "Auto-requeued stuck job '%s' (ID: %s) "
                "from offline worker '%s' "
                "(attempt %d/%d).",
                job.name, job.pk, worker_hostname,
                job.auto_requeue_count, _MAX_AUTO_REQUEUE,
            )
        return True
