# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker-facing job actions (claim, upload_output).

Extracted from jobs.py to keep file sizes under the 300-line limit.
"""

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from ..constants import UnrealKind
from ..constants_worker import WorkerApproval
from ..models import Job, JobFailure, JobStatus, QueueSetting, Worker
from ..models.job_failures import KEEPS_AWAY
from ..renderers import UnsupportedRendererError, get_strategy
from ..services.claim_device import device_of_claim
from ..services.claim_generation import claim_key_of, is_same_claim
from ..services.claim_limit import held_jobs_refusal
from ..services.row_locks import lock_own_rows
from ..services.worker_job_writes import JobWriteConflict
from .job_output_upload import store_and_attach_output
from .upload_helpers import validate_upload

logger = logging.getLogger(__name__)

# ``_claim_outcome`` result: this very claim has already been granted.
_RECLAIM = object()
PENDING_WORKER_MESSAGE = "This worker is waiting for approval."
DISABLED_WORKER_MESSAGE = "This machine is turned off for Sethlans."
GONE_WORKER_MESSAGE = "This worker is no longer enrolled."
OTHER_MACHINE_MESSAGE = "This memory test is for another machine."
NO_MACHINE_MESSAGE = "This memory test has no machine."
FAILED_HERE_MESSAGE = "This job failed on this machine; it is retried on another one."
PROJECT_PAUSED_MESSAGE = "Project is paused and its jobs cannot be claimed."
QUEUE_PAUSED_MESSAGE = "The queue is paused and no job can be claimed."


def _claim_outcome(job, worker, claim_key=''):
    """Decide a claim of the locked *job* by *worker*; ``claim_key`` names the claim.

    Returns:
        ``None`` to claim the job, ``_RECLAIM`` for the same claim sent
        again, which changes nothing (its answer was late or lost: the
        retried POST of a claim that already committed, FR-RT-4, #898), or
        the 409 rejection (any other value; the caller sends ``str()`` of it).
    """
    # Per-machine memory test, FR-MT-T-2: first, for every renderer.
    if job.target_worker_id is not None and job.target_worker_id != worker.pk:
        return OTHER_MACHINE_MESSAGE
    if job.target_worker_id is None and job.unreal_kind == UnrealKind.PILOT:
        return NO_MACHINE_MESSAGE
    # RT-4: read under the job lock, so a retry being written cannot be claimed past.
    if JobFailure.objects.filter(KEEPS_AWAY, job=job, worker=worker).exists():
        return FAILED_HERE_MESSAGE
    try:
        strategy = get_strategy(job.renderer)
    except UnsupportedRendererError:
        return f"Unsupported renderer '{job.renderer}'."
    if job.status == JobStatus.RENDERING and is_same_claim(job, worker, claim_key):
        return _RECLAIM
    # ``assigned_worker_id``: no lazy Worker SELECT while the row is locked.
    if job.status != JobStatus.QUEUED or job.assigned_worker_id is not None:
        return "Job is not available for claiming."
    if job.is_paused:
        return "Job is paused and cannot be claimed."
    # PP-4: no Project lock here (it would invert the Project -> Job -> Worker order, NF-1).
    # The flag is read with the locked row, so a claim that read it before a pause committed
    # still starts (accepted).
    if job.asset.project.is_paused:
        return PROJECT_PAUSED_MESSAGE
    # Renderer compatibility (defense-in-depth; Blender: the worker must
    # have the job's Blender version installed).
    rejection = strategy.claim_rejection(worker, job)
    return held_jobs_refusal(worker) if rejection is None else rejection


def _worker_refusal(worker):
    """Return the 409 text when the locked *worker* may not claim, else ``None`` (WM-GATE-2)."""
    if worker is None:
        return GONE_WORKER_MESSAGE
    if worker.approval != WorkerApproval.ACCEPTED:
        return PENDING_WORKER_MESSAGE
    if worker.disabled_at is not None:
        return DISABLED_WORKER_MESSAGE
    return None


def _claiming_worker(request):
    """Return ``(worker, None)`` for the claim body, or ``(None, response)``.

    The authenticated worker must match ``worker_id`` (no spoofing).
    """
    worker_id = (request.data or {}).get('worker_id')
    if not worker_id:
        return None, Response(
            {"error": "Missing 'worker_id' in request body."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Prevent worker identity spoofing: the authenticated worker
    # must match the worker_id in the request body.
    if hasattr(request.user, 'worker_profile'):
        if str(request.user.worker_profile.pk) != str(worker_id):
            return None, Response(
                {"detail": "Cannot claim jobs on behalf of "
                 "another worker."},
                status=status.HTTP_403_FORBIDDEN,
            )

    try:
        return Worker.objects.get(pk=worker_id), None
    except Worker.DoesNotExist:
        return None, Response(
            {"error": f"Worker with id '{worker_id}' not found."},
            status=status.HTTP_400_BAD_REQUEST,
        )


class JobWorkerActionsMixin:
    """Mixin providing worker-facing actions for JobViewSet."""

    @action(detail=True, methods=['post'])
    def claim(self, request, pk=None):
        """
        Atomically claim a job for a worker.

        Uses SELECT FOR UPDATE to lock the job row, preventing race
        conditions where multiple workers claim the same job.

        Expects a JSON body with `worker_id` (the Worker primary key),
        `device`, what the worker reserved for the job (#881): `kind`
        (`gpu` or `cpu`) and `card_keys`, and `claim_key`, a value the
        worker makes for this claim and sends again with each repeat of
        it (#898). An unusable device or key is not kept and never
        refuses the claim.

        The renderer strategy decides whether this worker may render the
        job (``claim_rejection``). A repeat of the claim that got the job
        is answered like the first one and changes nothing; any other
        claim of a job that is taken is refused, also one by the same
        worker (a second process with its identity).

        Returns:
            200 on success with updated job data.
            400 if worker_id is missing or invalid.
            404 if job not found.
            409 if job is already claimed or not in QUEUED status, the job,
                its project or the whole queue is paused, the renderer
                strategy rejects this worker, or it already holds as
                many jobs as one worker may (``claim_limit``).
        """
        worker, error_response = _claiming_worker(request)
        if error_response is not None:
            return error_response

        try:
            with transaction.atomic():
                # Lock only the job row: the joins are nullable, and
                # PostgreSQL rejects FOR UPDATE on an outer join (#216).
                job = lock_own_rows(
                    Job.objects,
                    'blender_version',
                    'asset__project__blender_version',
                    'asset__project',
                ).get(pk=pk)
                # Job, then the caller's own Worker row (``worker_locks``
                # order): a Disable that committed first is seen here (WM-GATE-2).
                worker = lock_own_rows(Worker.objects).filter(pk=worker.pk).first()
                claim_key = claim_key_of(request.data)
                outcome = _worker_refusal(worker) or _claim_outcome(job, worker, claim_key)
                if outcome is None and QueueSetting.paused_now():  # #900: as the poll, for every new claim
                    outcome = QUEUE_PAUSED_MESSAGE
                # Fail closed: only ``None`` claims; anything other than
                # ``_RECLAIM`` (whatever its type) is a rejection.
                if outcome is None:
                    job.status = JobStatus.RENDERING
                    job.assigned_worker = worker
                    job.claim_device = device_of_claim(worker, request.data.get('device'), job.pk)
                    job.claim_key = claim_key
                    job.claim_generation += 1  # #224: a new claim, a new number
                    job.started_at = timezone.now()
                    get_strategy(job.renderer).note_claim(worker, job)
                    job.save()
                elif outcome is not _RECLAIM:
                    return Response(
                        {"error": str(outcome)},
                        status=status.HTTP_409_CONFLICT,
                    )

        except Job.DoesNotExist:
            return Response(
                {"error": "Job not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if outcome is _RECLAIM:
            logger.info(
                "Job '%s' (ID: %s): worker '%s' sent its claim again; confirmed.",
                job.name, job.pk, worker.name,
            )
        else:
            logger.info(
                f"Job '{job.name}' (ID: {job.pk}) claimed by worker "
                f"'{worker.hostname}' (ID: {worker.pk})."
            )
        serializer = self.get_serializer(job)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], parser_classes=[MultiPartParser])
    def upload_output(self, request, pk=None):
        """
        Action for a worker to upload the final rendered output file for a job.

        Expects a multipart/form-data request with a file field named ``output_file``
        and an optional ``thumbnail`` file field (PNG). Validates both files.
        Saving the output file triggers a post_save signal for thumbnail generation.

        Issue #217: the files are stored first, then the job row is locked
        and re-checked (still RENDERING, still assigned to this worker)
        and only ``output_file``/``thumbnail`` are saved.  A job canceled
        or requeued meanwhile gets 409, an unchanged row and no stored
        files.  ``post_save`` defers server-side thumbnail generation to
        ``transaction.on_commit`` (#118), and SQLite lock errors retry the
        locked write (``run_with_lock_retry``).
        """
        job = self.get_object()

        if job.status == JobStatus.CANCELED:
            return Response(
                {"error": "Cannot upload output for a canceled job."},
                status=status.HTTP_409_CONFLICT,
            )

        self._check_worker_owns_job(request, job)
        file_obj = request.data.get('output_file')

        if not file_obj:
            return Response(
                {"error": "Missing 'output_file' in request."},
                status=status.HTTP_400_BAD_REQUEST
            )

        error = validate_upload(file_obj)
        if error:
            return Response(
                {"error": error},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            job = store_and_attach_output(
                job, request.user.worker_profile, file_obj,
                thumb_file=request.data.get('thumbnail'),
            )
        except JobWriteConflict as exc:
            logger.warning(
                "Rejected output upload for job %s: %s", pk, exc,
            )
            return Response(
                {"error": str(exc)}, status=status.HTTP_409_CONFLICT,
            )

        logger.info(
            f"Received output file for job ID {job.id}. "
            f"Saved to {job.output_file.name}"
        )
        serializer = self.get_serializer(job)
        return Response(serializer.data, status=status.HTTP_200_OK)
