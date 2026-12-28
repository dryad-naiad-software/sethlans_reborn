# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unreal retries that lose their last machine later (RT-6).

A retried piece or sound job waits in the queue.  If every other machine
that could take it turns ``does_not_fit`` or ``failed``, or is disabled or
removed, nothing would ever claim it.  The fits-nowhere stop cannot see such
a job (its key usually still has a ``fits`` record on the machine that
failed), so the heartbeat sweep of an Unreal-enabled worker runs this after
its stop rows (``machine_sweep.ensure_for_worker``):

1. **Read, no locks:** QUEUED ``render``, ``audio`` and ``shots`` jobs of the builds the
   sweeping worker reports with at least one row that keeps its machine away
   (``job_failures.KEEPS_AWAY``: every failure, and a refusal of a sound or
   shots job) or that filled a graphics card (#788: its mark keeps no machine
   away, but a ``fits`` result of a machine that is disabled or refuses the project
   hides the job from the fits-nowhere stop), oldest ``queued_at`` first, in pages
   of ``SWEEP_MAX_KEYS`` by ``(queued_at, id)``.
2. **Confirm, no locks, per page:** ``other_machine_exists_many(available=False)``
   keeps the jobs without a machine, at most ``SWEEP_MAX_KEYS`` in all.  The read
   is not capped before this step: jobs at the head that still have a machine
   never hide later ones that lost theirs.
3. **Stop, own transaction per project:** ``lock_project``, the jobs locked in
   ascending id and re-checked, ``lock_workers()``, the per-job check again with the
   pair states read under those locks, then ERROR with the RT-5 text (the refusal's
   reason for a refused sound or shots job; the full card's without a counted try),
   one ``update()`` per distinct message, and the submission refresh; a ``shots`` job's discovery is settled after the commit.

``available=False`` throughout (RT-6): a machine that is only offline or
held does not end a retry.
"""

import logging
from collections import defaultdict

from django.db import transaction
from django.db.models import Exists, OuterRef, Q

from ..constants import UnrealKind
from ..models import FailureKind, Job, JobFailure, JobStatus, Project
from ..models.job_failures import COUNTED_TRY, KEEPS_AWAY
from .fits_nowhere import write_stops
from .job_refusal import full_card_message, newest_error, nobody_message, refusal_reason
from .job_retry import no_machine_message, other_machine_exists, other_machine_exists_many
from .machine_sweep import SWEEP_MAX_KEYS
from .row_locks import lock_own_rows
from .sequence_discovery import settle_for_job
from .unreal_pilot import lock_project
from .worker_locks import lock_workers, workers_locked

logger = logging.getLogger(__name__)

_KINDS = (UnrealKind.RENDER, UnrealKind.AUDIO, UnrealKind.SHOTS)


def _retried():
    """QUEUED render, audio and shots jobs with a row that keeps its machine away or of a full card, as a queryset."""
    return Job.objects.filter(status=JobStatus.QUEUED, unreal_kind__in=_KINDS).filter(
        Exists(JobFailure.objects.filter(KEEPS_AWAY | Q(kind=FailureKind.CARD_FULL), job=OuterRef('pk'))))


def _message(job):
    """The ERROR text of a job that lost its last machine: the refusal's, else the last failure's (RT-5)."""
    reason = None if job.unreal_kind == UnrealKind.RENDER else refusal_reason(job.failures.all())
    if reason is not None:
        return nobody_message(reason)
    history = list(job.failures.filter(COUNTED_TRY).order_by('failed_at', 'pk').values_list('worker_name', 'error'))
    if not history:  # nothing but the mark of a full card
        return full_card_message(newest_error(job.failures.all(), FailureKind.CARD_FULL))
    return no_machine_message([name for name, _error in history], history[-1][1])


def _lost(builds):
    """Steps 1 and 2: the ``(project id, job id)`` pairs of retried jobs that have no machine left."""
    found, after = [], None
    while len(found) < SWEEP_MAX_KEYS:
        page = _retried().filter(engine_build__in=builds)
        if after is not None:
            page = page.filter(Q(queued_at__gt=after[0]) | Q(queued_at=after[0], pk__gt=after[1]))
        jobs = list(page.select_related('asset__project', 'sequence_submission').order_by(
            'queued_at', 'pk')[:SWEEP_MAX_KEYS])
        if not jobs:
            break
        survivors = other_machine_exists_many(jobs, available=False)
        found += [(job.asset.project_id, job.pk) for job in jobs if job.pk not in survivors]
        if len(jobs) < SWEEP_MAX_KEYS:
            break
        after = (jobs[-1].queued_at, jobs[-1].pk)
    return found[:SWEEP_MAX_KEYS]


def stop_project(project_id, job_ids):
    """Step 3: ERROR the ``job_ids`` of one project that still have no machine; the number stopped.

    Raises:
        RuntimeError: called in a transaction that already locked the Worker rows (the
            Project and Job locks come first, so the stop starts its own transaction).
    """
    if workers_locked():
        raise RuntimeError("retry_sweep.stop_project must run in its own transaction, not after lock_workers")
    with transaction.atomic():
        try:
            lock_project(Project(pk=project_id))
        except Project.DoesNotExist:
            return 0
        rows = lock_own_rows(_retried().filter(pk__in=sorted(job_ids)), 'asset__project', 'sequence_submission')
        jobs = list(rows.order_by('pk'))
        lock_workers()  # after the Job rows; the pair states are read under it
        by_message, submissions = defaultdict(list), {}
        for job in jobs:
            if other_machine_exists(job, available=False):
                continue
            text = _message(job)
            if job.unreal_kind == UnrealKind.SHOTS:
                # ``write_stops`` sends no post_save: the discovery is settled here, under its own project lock.
                transaction.on_commit(lambda pk=job.pk: settle_for_job(pk), robust=True)
            by_message[text].append(job.pk)
            if job.sequence_submission_id is not None:
                submissions.setdefault(job.sequence_submission_id, text)
        write_stops(by_message, submissions)
        stopped = sum(len(pks) for pks in by_message.values())
        if stopped:
            logger.warning("Unreal retry lost its last machine: stopped %d queued job(s) of project %s.",
                           stopped, project_id)
        return stopped


def stop_lost_retries(builds):
    """RT-6: stop the retried Unreal jobs of ``builds`` that lost their last machine; the number stopped."""
    try:
        lost = _lost(builds)
    except Exception:  # the next heartbeat repeats the read
        logger.warning("Retry sweep read failed; retried next heartbeat.", exc_info=True)
        return 0
    by_project = defaultdict(list)
    for project_id, job_id in lost:
        by_project[project_id].append(job_id)
    stopped = 0
    for project_id, ids in by_project.items():
        try:
            stopped += stop_project(project_id, ids)
        except Exception:  # one bad project must not block the later ones
            logger.warning("Retry sweep stop for project %s failed; retried next heartbeat.", project_id, exc_info=True)
    return stopped
