# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker watch's housekeeping (worker management WM-ADM-3, WM-ENR-4, WM-AL-1).

* :func:`take_back_from_disabled`: the safety net for a Disable whose
  take-back stopped early (a database error): every RENDERING job of a
  disabled worker goes back to the queue, uncounted, one Job-first
  transaction per job.
* :func:`remove_stale_pending`: pending workers with no heartbeat for 7 days
  are removed through Remove's lock-then-delete path.
* :func:`prune_notifications`: the alert caps; the watch is the only pruning
  writer.  The cutoff row is read in Python and older rows are deleted by
  value, so no ``LIMIT`` sits inside an ``IN`` subquery (MySQL refuses it).
* :func:`prune_render_records`: the render history older than 90 days, a
  bounded number of rows in each tick (#885).
"""

import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..constants_worker import TAKEN_BACK_DISABLED, NotificationKind, WorkerApproval
from ..models import Job, JobStatus, Notification, RenderRecord, Worker
from ..parent_status import take_write_lock
from ..views.stuck_jobs import requeue_uncounted
from . import worker_admin
from .render_records import RECORDS_KEPT_DAYS
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)

STALE_PENDING_DAYS = 7
OFFLINE_ALERT_CAP = 500
PENDING_ALERT_CAP = 100
MANAGER_ALERT_CAP = 20
RECORDS_PER_TICK = 1000
_CAPPED_KINDS = (
    ((NotificationKind.WORKER_OFFLINE, NotificationKind.WORKER_ONLINE), OFFLINE_ALERT_CAP),
    ((NotificationKind.WORKER_PENDING, NotificationKind.WORKER_RENAMED), PENDING_ALERT_CAP),
    ((NotificationKind.USER_PENDING,), PENDING_ALERT_CAP),
    ((NotificationKind.SIGN_IN_GUESSING,), PENDING_ALERT_CAP),
    ((NotificationKind.DISK_LOW,), MANAGER_ALERT_CAP),
    ((NotificationKind.CERTIFICATE_CHANGED,), MANAGER_ALERT_CAP),
)


def _take_back_disabled_job(job_pk, worker_pk, message):
    """Take one job back, uncounted, in its own Job-first transaction; return whether it was.

    The worker is read again under the Job lock (a plain read, no Worker lock): an Enable in between keeps its job.
    """
    with transaction.atomic():
        take_write_lock(Job.objects.filter(pk=job_pk))  # SQLite takes its write lock now
        job = lock_own_rows(Job.objects).filter(pk=job_pk).first()
        if job is None or job.status != JobStatus.RENDERING or job.assigned_worker_id != worker_pk:
            return False
        if not Worker.objects.filter(pk=worker_pk, disabled_at__isnull=False).exists():
            return False
        requeue_uncounted(job, message)
    return True


def take_back_from_disabled(stop=None):
    """Requeue every RENDERING job of a disabled worker (WM-ADM-3 step 3); return how many.

    Once Disable committed no claim can succeed, so a RENDERING job of a
    disabled worker is a leftover of a take-back that stopped early.
    """
    pairs = list(Job.objects.filter(
        status=JobStatus.RENDERING, assigned_worker__disabled_at__isnull=False,
    ).order_by('pk').values_list('pk', 'assigned_worker_id'))
    count = 0
    for job_pk, worker_pk in pairs:
        if stop is not None and stop.is_set():
            break
        try:
            count += _take_back_disabled_job(job_pk, worker_pk, TAKEN_BACK_DISABLED)
        except Exception:  # noqa: BLE001 - one job must not stop the rest
            logger.exception("Watch: taking job %s back from disabled worker id=%s failed.", job_pk, worker_pk)
    return count


def remove_stale_pending(now=None, stop=None):
    """Remove pending workers with no heartbeat for 7 days (WM-ENR-4); return how many."""
    stale_before = (now or timezone.now()) - timedelta(days=STALE_PENDING_DAYS)
    pks = list(Worker.objects.filter(
        approval=WorkerApproval.PENDING, last_seen__lt=stale_before,
    ).values_list('pk', flat=True))
    removed = 0
    for pk in pks:
        if stop is not None and stop.is_set():
            break
        try:
            if worker_admin.remove_if_stale_pending(pk, stale_before):
                removed += 1
                logger.info("Watch: removed pending worker id=%s (no heartbeat for %d days).", pk, STALE_PENDING_DAYS)
        except Exception:  # noqa: BLE001 - one worker must not stop the rest
            logger.warning("Watch: removing stale pending worker id=%s failed.", pk, exc_info=True)
    return removed


def _older_than(created_at, pk):
    return Q(created_at__lt=created_at) | Q(created_at=created_at, pk__lt=pk)


def _prune_kinds(kinds, cap):
    """Keep the newest ``cap`` alerts of ``kinds``; acknowledged ones go first. Return how many were deleted."""
    rows = Notification.objects.filter(kind__in=kinds)
    cutoff = list(rows.order_by('-created_at', '-pk').values_list('created_at', 'pk')[cap - 1:cap])
    if not cutoff:
        return 0
    older = rows.filter(_older_than(*cutoff[0]))
    deleted = older.filter(acknowledged_at__isnull=False).delete()[0]
    return deleted + older.delete()[0]


def prune_notifications():
    """Apply the alert caps (WM-AL-1); return how many alerts were deleted."""
    return sum(_prune_kinds(kinds, cap) for kinds, cap in _CAPPED_KINDS)


def prune_render_records(now=None):
    """Delete the oldest records past ``RECORDS_KEPT_DAYS``, at most ``RECORDS_PER_TICK``; return how many.

    Nobody else changes or deletes a record, so the rows need no lock order.
    """
    before = (now or timezone.now()) - timedelta(days=RECORDS_KEPT_DAYS)
    old = list(RenderRecord.objects.filter(ended_at__lt=before).order_by('ended_at', 'pk').values_list(
        'pk', flat=True)[:RECORDS_PER_TICK])
    return RenderRecord.objects.filter(pk__in=old).delete()[0] if old else 0
