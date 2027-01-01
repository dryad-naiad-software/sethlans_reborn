# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import logging

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from ..ownership import OwnedFilterBackend, OwnedQuerysetMixin
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from ..client_token_scope import ClientTokenScopeMixin
from ..job_transitions import may_become
from ..models import Job, JobFailure, JobStatus, QueueSetting, RecordResult
from ..permissions import IsAcceptedWorker, IsAdmin, IsPerson, IsWorker
from ..worker_states import is_eligible
from ..renderers.unreal_machine import piece_target_annotation
from ..serializers import JobSerializer
from ..services.job_retry import clear_failures
from ..services.render_records import record_exits
from ..services.requeue_files import clear_job_files
from .job_memory_report import JobMemoryReportMixin
from .job_output_read import JobOutputReadMixin
from .job_person_rules import JobPersonRulesMixin
from .job_pause_actions import JobPauseActionsMixin
from .job_pilot_actions import JobPilotActionsMixin, pilot_requeue_refusal
from .job_release_actions import JobReleaseActionsMixin
from .job_sequence_actions import JobSequenceActionsMixin
from .job_sound_actions import JobSoundActionsMixin
from .job_poll_filters import (
    LIST_PARAMETERS, apply_device_prefs_filter, apply_worker_poll_filters,
)
from .job_worker_actions import JobWorkerActionsMixin
from .job_worker_update import JobWorkerUpdateMixin
from .job_yield_actions import JobYieldActionsMixin
from .priority_actions import PriorityActionsMixin

logger = logging.getLogger(__name__)

# UR-DO-1: what a person does with their own jobs; PUT, PATCH and the rest stay admin-only.
# ``last_output`` is refused by the view itself, after the 404 for somebody else's job.
PERSON_ACTIONS = ('create', 'destroy', 'cancel', 'requeue', 'pause', 'unpause', 'set_priority', 'last_output')


@extend_schema_view(
    list=extend_schema(tags=['Management UI'], parameters=LIST_PARAMETERS),
    retrieve=extend_schema(tags=['Management UI']),
    create=extend_schema(tags=['Management UI']),
    update=extend_schema(tags=['Management UI']),
    partial_update=extend_schema(tags=['Management UI']),
    destroy=extend_schema(tags=['Management UI'], responses={
        204: None, 409: OpenApiResponse(description='{"error": "A file made from this job is still being built; ..."}')}),
    cancel=extend_schema(tags=['Management UI']),
    requeue=extend_schema(tags=['Management UI']),
    pause=extend_schema(tags=['Management UI']),
    unpause=extend_schema(tags=['Management UI']),
    claim=extend_schema(tags=['Worker Agent']),
    upload_output=extend_schema(tags=['Worker Agent']),
    yield_requeue=extend_schema(tags=['Worker Agent']),
)
class JobViewSet(
    ClientTokenScopeMixin,
    OwnedQuerysetMixin,
    JobPersonRulesMixin,
    PriorityActionsMixin,
    JobPilotActionsMixin,
    JobMemoryReportMixin,
    JobOutputReadMixin,
    JobSequenceActionsMixin,
    JobSoundActionsMixin,
    JobReleaseActionsMixin,
    JobYieldActionsMixin,
    JobPauseActionsMixin,
    JobWorkerActionsMixin,
    JobWorkerUpdateMixin,
    viewsets.ModelViewSet,
):
    """
    API endpoint that allows render jobs to be viewed or created.

    Workers use this endpoint to poll for new jobs, claim them for rendering,
    and update their status and final output.
    """
    queryset = Job.objects.all()
    serializer_class = JobSerializer
    filter_backends = [OwnedFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = [
        'status', 'assigned_worker', 'animation', 'asset__project',
        'tiled_job', 'renderer',
    ]
    search_fields = ['name', 'asset__name', 'asset__project__name']
    ordering_fields = ['submitted_at', 'status', 'name']

    def get_permissions(self):
        if self.action in ('claim', 'upload_output', 'yield_requeue', 'release', 'pilot_result', 'shots_result',
                           'frames', 'piece_result', 'sound_result', 'memory_report'):
            return [IsWorker()]
        elif self.action == 'list' and self._is_worker_poll():
            # A pending or disabled worker polls too and gets 200 [] (WM-GATE-1).
            return [(IsAdmin | IsWorker)()]
        elif self.action in ('list', 'retrieve'):
            return [(IsPerson | IsAcceptedWorker)()]
        elif self.action == 'partial_update':
            return [(IsAdmin | IsWorker)()]
        elif self.action in PERSON_ACTIONS:
            return [IsPerson()]
        else:
            return [IsAdmin()]

    def _is_worker_poll(self):
        """Whether the request is a worker poll: ``status`` and ``assigned_worker__isnull`` both given."""
        params = self.request.query_params
        return 'status' in params and 'assigned_worker__isnull' in params

    def get_queryset(self):
        """
        Overrides the default queryset to allow filtering by a worker's
        currently free device preferences, renderer and version
        compatibility, and to exclude paused jobs when workers poll.
        A worker poll is ordered by priority, then oldest first (FR-RT-15, PR-5); other lists
        keep ``Job.Meta.ordering`` (newest first).
        """
        queryset = super().get_queryset().select_related(
            'blender_version',
            'asset__project__blender_version',
            # UR-SC-4: ``scene_guard`` reads the project owner and its worker-profile check.
            'asset__project__owner__worker_profile',
            'assigned_worker',
        )
        if self.action == 'list':
            queryset = queryset.defer('last_output')  # up to 64 KB a row, and in no list (#889)
        # The piece key of audio jobs: no query per row.
        # The routing note reads the page's machine states in one query
        # (``services/machine_rows.py``, FR-MT-U-2).
        queryset = queryset.annotate(**piece_target_annotation())
        # RT-9: ``retry_count``, ``failed_on`` and the routing note read these, one query per page.
        queryset = queryset.prefetch_related(Prefetch(
            'failures', queryset=JobFailure.objects.order_by('failed_at', 'pk'),
        ))

        # A worker poll is identified by the presence of these specific query parameters.
        if self._is_worker_poll():
            if QueueSetting.get_instance().queue_paused or not self._poller_is_eligible():
                return queryset.none()
            queryset = queryset.filter(is_paused=False, asset__project__is_paused=False)  # PP-3
            queryset = apply_worker_poll_filters(
                queryset, self.request.query_params,
                getattr(self.request.user, 'worker_profile', None),
            )

        return apply_device_prefs_filter(queryset, self.request.query_params)

    def _poller_is_eligible(self):
        """Whether a poll may see jobs: not a pending or disabled worker (WM-GATE-1).

        Admin sessions and client tokens are not workers and keep today's poll.
        """
        worker = getattr(self.request.user, 'worker_profile', None)
        if worker is None:
            return True
        return is_eligible(worker)

    def get_object(self):
        """Load the job once per request (``partial_update`` reads it twice)."""
        if getattr(self, '_object', None) is None:
            self._object = super().get_object()
        return self._object

    def partial_update(self, request, *args, **kwargs):
        """Worker checks before validation, in this order.

        A worker's status ERROR report may carry ``failure_kind`` (``machine``, ``project``,
        ``refused``, ``card_full`` or ``card_fault``; all but the first for Unreal jobs only: a ``project`` failure is not
        retried on another machine, RT-12; a ``refused`` job, one the machine cannot do at all, goes
        to another machine without a counted try; a render that filled the graphics card's memory,
        ``card_full``, waits once per machine for that machine's next memory test, not counted; ``card_fault``, the
        graphics card stopped answering and the machine now refuses the project, counts as ``machine``,
        and from two machines on the version's other jobs wait until an admin lets it go on, #785).
        Any other value counts as ``machine``; the report is never rejected for it.

        A job not assigned to the calling worker gets 409 (#247); keys
        outside the renderer's allowlist get 400 (FR-RT-14); a report on a
        job that is already finished gets 409 (#225).
        """
        if IsWorker().has_permission(request, self):
            self._check_worker_owns_job(request, self.get_object())
            self._enforce_worker_patch_allowlist(request, self.get_object())
            self._reject_report_on_terminal_job(request, self.get_object())
        return super().partial_update(request, *args, **kwargs)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """
        Cancels a render job, setting its status to 'CANCELED'.

        Uses SELECT FOR UPDATE to prevent a race where a worker completes
        a job between the status check and the status mutation.

        Returns:
            A Response containing the updated job data.
        """
        try:
            pk = self.visible_pk()  # the caller's scope first, then the lock
            with transaction.atomic():
                job = Job.objects.select_for_update().get(pk=pk)
                self.recheck_visible(job)

                if not may_become(job.status, JobStatus.CANCELED):
                    return Response(
                        {"error": f"Cannot cancel a job in '{job.status}' status."},
                        status=status.HTTP_409_CONFLICT,
                    )
                old_status = job.status
                record_exits(job.pk, RecordResult.CANCELED)
                job.status = JobStatus.CANCELED
                job.is_paused = False
                job.completed_at = timezone.now()
                job.save()
        except Job.DoesNotExist:
            return Response(
                {"error": "Job not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        logger.info(
            f"Job '{job.name}' (ID: {job.id}) CANCELED. "
            f"Status: {old_status} -> {job.status}."
        )
        serializer = self.get_serializer(job)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def requeue(self, request, pk=None):
        """
        Requeue a failed or canceled job, resetting it to QUEUED status.

        Uses SELECT FOR UPDATE to prevent races with concurrent worker
        updates. Only jobs in ERROR or CANCELED status can be requeued.

        Returns:
            200 on success with updated job data.
            404 if job not found.
            409 if job status does not allow requeue.
        """
        try:
            pk = self.visible_pk()  # the caller's scope first, then the lock
            with transaction.atomic():
                job = Job.objects.select_for_update().get(pk=pk)
                self.recheck_visible(job)
                self.require_unreal_job(job)
                refusal = pilot_requeue_refusal(job)
                if refusal is not None:
                    return Response({"error": refusal}, status=status.HTTP_409_CONFLICT)

                if not may_become(job.status, JobStatus.QUEUED):
                    return Response(
                        {"error": f"Cannot requeue a job in '{job.status}' status."},
                        status=status.HTTP_409_CONFLICT,
                    )
                old_status = job.status
                job.status = JobStatus.QUEUED
                job.assigned_worker = None
                job.started_at = None
                job.completed_at = None
                job.error_message = ''
                job.last_output = ''
                job.auto_requeue_count = 0
                job.is_paused = False
                job.unreal_memory_report = None
                job.save(update_fields=[
                    'status', 'assigned_worker', 'started_at',
                    'completed_at', 'error_message', 'last_output',
                    'auto_requeue_count', 'is_paused', 'unreal_memory_report',
                    *clear_job_files(job),  # #252
                ])
                clear_failures([job.pk])  # RT-7: a manual requeue starts fresh
        except Job.DoesNotExist:
            return Response(
                {"error": "Job not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        logger.info(
            f"Job '{job.name}' (ID: {job.id}) requeued from {old_status}."
        )
        return Response(
            self.get_serializer(job).data, status=status.HTTP_200_OK,
        )
