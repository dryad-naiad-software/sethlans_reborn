# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Job writes from the API that cannot undo a concurrent change (#217).

A worker status PATCH, an output upload and an admin PATCH used to save
the whole job row from an unlocked copy read at the start of the request,
so a cancel, requeue or worker report committed in between was silently
overwritten.

Every such write now runs inside ``transaction.atomic()`` and:

1. locks the job row only (:func:`lock_own_rows`, safe on PostgreSQL);
2. re-checks the locked row: a worker write needs the job still RENDERING
   and still assigned to that worker, under the same
   claim (``claim_generation.py``, #224); a requested status change must be
   valid from the job's *current* status (``VALID_STATUS_TRANSITIONS``);
3. saves with ``update_fields`` limited to the fields the request sent.  A
   write that finishes the job also notes the end time, by this manager's
   clock like ``started_at`` (#858); nobody can send it.

A failed re-check raises :class:`JobWriteConflict` (the views map it to
HTTP 409) and nothing is written.  ``post_save`` still fires for the
saved row, inside the transaction and after the job lock, which keeps the
Job -> parent lock order documented in ``parent_status.py``.

The whole transaction is retried on SQLite lock errors (issue #118, see
``lock_retry.py``), but never once it has committed: ``on_commit``
callbacks (thumbnail generation, assembly) run inside ``Atomic.__exit__``,
so their errors would otherwise look like a failed write.  See
:func:`_locked_write`.  Files are written to storage once, before the
transaction.
"""

import logging

from django.db import transaction
from django.utils import timezone

from ..models import Job, JobStatus
from ..serializers.jobs import VALID_STATUS_TRANSITIONS
from .claim_generation import holds_claim
from .job_kind_rules import (  # noqa: F401  (the message helpers are re-exported)
    done_only_by_result, never_requeued, pilot_done_message, pilot_requeue_message,
)
from .job_retry import fresh_start, record_failure
from .lock_retry import run_with_lock_retry  # noqa: F401  (re-exported: other writers import it from here)
from .render_records import RESULT_OF, record_exits
from .requeue_files import delete_on_commit
from .row_locks import lock_own_rows
from .worker_texts import for_persons

logger = logging.getLogger(__name__)

# Fields a worker may change through ``PATCH /api/jobs/{id}/``.  These are
# exactly what the worker agent sends: its result report (``job_report``)
# and the crash report of the job thread.
WORKER_PATCH_FIELDS = frozenset({
    'status',
    'last_output',
    'error_message',
    'render_time_seconds',
})

# Keys a worker's status PATCH may carry that are never saved: ``failure_kind`` (RT-12) is read by the write,
# ``completed_at`` is ignored (#858: an end time by the worker's clock, which may be wrong).
# The Unreal PATCH allowlist may name them next to ``WORKER_PATCH_FIELDS``.
WORKER_REPORT_ONLY_FIELDS = frozenset({'failure_kind', 'completed_at'})

# The 409 text for a worker write on a job not assigned to it.
NOT_ASSIGNED_MESSAGE = "Job is no longer assigned to this worker; the update was not applied."


class JobWriteConflict(Exception):
    """The locked job no longer accepts this write (HTTP 409)."""


class PilotDoneRefused(Exception):
    """A write would set a pilot job DONE outside ``pilot-result/`` (HTTP 400)."""


def refuse_pilot_status(job, changes):
    """Refuse a status a manager-created job may not be given by a PATCH or PUT.

    Every caller and write path, checked on the locked row
    (``job_kind_rules``; FR-RT-14, FR-PM-9):

    * DONE -- :class:`PilotDoneRefused` (400): a pilot, ``shots`` or
      ``audio`` job becomes DONE only through its result endpoint;
    * QUEUED -- :class:`JobWriteConflict` (409): a failed or canceled pilot
      or ``shots`` job is never revived; a retry or a new discovery
      replaces it.
    """
    if 'status' not in changes:
        return
    if changes['status'] == JobStatus.DONE and done_only_by_result(job):
        raise PilotDoneRefused(pilot_done_message(job))
    if changes['status'] == JobStatus.QUEUED and never_requeued(job):
        raise JobWriteConflict(pilot_requeue_message(job))


def ensure_worker_can_write(job, worker):
    """Raise :class:`JobWriteConflict` unless ``worker`` still holds this claim of ``job``.

    Call on the locked row.  A canceled, requeued, yielded or stuck-job
    reaped job fails here: it is no longer RENDERING, or no longer
    assigned to this worker.
    """
    if not holds_claim(job, worker):
        raise JobWriteConflict(NOT_ASSIGNED_MESSAGE)
    if job.status != JobStatus.RENDERING:
        raise JobWriteConflict(
            f"Job is in '{job.status}' status, not RENDERING; "
            "the update was not applied."
        )


def ensure_valid_transition(job, new_status):
    """Raise :class:`JobWriteConflict` if ``job`` cannot move to ``new_status``.

    Checked against the locked row: the serializer validated the
    transition against the unlocked copy, which may be stale.
    """
    allowed = VALID_STATUS_TRANSITIONS.get(job.status, [])
    if new_status not in allowed:
        raise JobWriteConflict(
            f"Invalid status transition from {job.status} to {new_status}."
        )


def _locked_write(job_pk, apply, before=None):
    """Lock the job, ``apply(job)``, commit; retry only uncommitted attempts.

    ``before()``, when given, runs as the transaction's first statement,
    before the job lock (the project lock of FR-PM-10: Project -> Job).

    ``apply`` re-checks the locked row (raising :class:`JobWriteConflict`)
    and saves it.  A sentinel registered as the first ``on_commit``
    callback records the commit.  If a later callback then raises (a
    thumbnail save that hits "database is locked", for example), the
    write itself succeeded: the error is logged and the committed job is
    returned, so the write is neither retried nor reported as failed.

    Returns:
        The locked and saved ``Job`` instance.
    """
    def _attempt():
        committed = []
        result = []
        try:
            with transaction.atomic(durable=True):
                transaction.on_commit(lambda: committed.append(True))
                if before is not None:
                    before()
                job = lock_own_rows(Job.objects).get(pk=job_pk)
                apply(job)
                result.append(job)
        except Exception:
            if not committed:
                raise
            logger.exception(
                "Job %s write committed, but a post-commit callback "
                "failed; not retrying the write.", job_pk,
            )
        return result[0]

    return run_with_lock_retry(_attempt, job_pk)


def _set_and_save(job, changes):
    if changes.get('status') == JobStatus.QUEUED:
        changes['unreal_memory_report'] = None  # per-machine FR-MT-R-2: queued again, no accepted report
    if changes.get('status') in RESULT_OF:
        now = timezone.now()  # one end for the job and its line in the history; a finished job takes no second (#858, #885)
        record_exits(job.pk, RESULT_OF[changes['status']], seconds=changes.get('render_time_seconds'), ended_at=now)
        changes = {**changes, 'completed_at': now}
    for field, value in changes.items():
        setattr(job, field, value)
    job.save(update_fields=sorted(changes))


def apply_worker_patch(job_pk, worker, changes, failure_kind=None):
    """Apply a worker's validated PATCH ``changes`` to the locked job.

    Persons read the ``error_message``, so it is stored masked (``worker_texts``).
    A status ERROR may be retried on another machine instead (RT-3, ``job_retry``).

    Args:
        job_pk: Primary key of the job.
        worker: The calling ``Worker``.
        changes: Validated serializer data; keys must be in
            ``WORKER_PATCH_FIELDS``.
        failure_kind: The normalised ``FailureKind`` the worker reported (RT-12), or ``None``.

    Returns:
        The updated ``Job`` instance.

    Raises:
        JobWriteConflict: the job was canceled, requeued or reassigned, or
            the status change is not valid from its current status.
        ValueError: ``changes`` holds a field workers may not write.
    """
    disallowed = set(changes) - WORKER_PATCH_FIELDS
    if disallowed:
        raise ValueError(f"Workers cannot write {sorted(disallowed)}.")
    if changes.get('status') == JobStatus.ERROR:
        changes = {'last_output': '', **changes}  # #889: else the output of an earlier try passes for this one's
    if changes.get('error_message'):
        changes = {**changes, 'error_message': for_persons(changes['error_message'])[0]}

    def _apply(job):
        ensure_worker_can_write(job, worker)
        refuse_pilot_status(job, changes)
        if 'status' in changes:
            ensure_valid_transition(job, changes['status'])
        stored = record_failure(job, worker, changes, failure_kind)  # None: saved as a retry (RT-3)
        if stored is not None:
            _set_and_save(job, stored)

    return _locked_write(job_pk, _apply)


def apply_admin_patch(job_pk, changes, before=None, after=None):
    """Apply an admin's validated PATCH/PUT ``changes`` to the locked job.

    Only the sent fields are written, so a worker report or claim that
    committed after the admin's read survives.  A requested status change
    is re-validated against the locked row.

    ``before()`` runs first in the transaction (the project lock) and
    ``after(job)`` after the save (the renderer's update hook).

    Raises:
        JobWriteConflict: the status change is no longer valid.
        PilotDoneRefused: the write would set a pilot DONE.
        JobWriteConflict: also when the write would set a pilot QUEUED.
    """
    def _apply(job):
        refuse_pilot_status(job, changes)
        if 'status' in changes:
            ensure_valid_transition(job, changes['status'])
        _set_and_save(job, fresh_start(job, changes))  # RT-7: a requeue by PATCH starts fresh too
        if after is not None:
            after(job)

    return _locked_write(job_pk, _apply, before=before)


def attach_worker_output(job_pk, worker, output_name, thumbnail_name=None):
    """Point the locked job at already-stored output (and thumbnail) files.

    Writes only ``output_file`` (and ``thumbnail`` when given).  Both are
    written in one ``save()`` so the ``post_save`` handler sees a
    worker-provided thumbnail and skips server-side generation.  The files of
    an earlier upload of the same claim go (#897: it arrived, but its answer was
    lost and the worker sent it again).

    Returns:
        The updated ``Job`` instance.

    Raises:
        JobWriteConflict: the job no longer accepts output from ``worker``.
    """
    fields = {'output_file': output_name}
    if thumbnail_name:
        fields['thumbnail'] = thumbnail_name

    def _apply(job):
        ensure_worker_can_write(job, worker)
        replaced = {field: [getattr(job, field).name] for field in fields if getattr(job, field).name != fields[field]}
        _set_and_save(job, fields)
        delete_on_commit(replaced)

    return _locked_write(job_pk, _apply)
