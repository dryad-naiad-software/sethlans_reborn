# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import logging

from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from ..client_token_scope import ClientTokenScopeMixin
from ..job_transitions import canceled_fields
from ..models import Asset, Job, JobStatus, Project, RecordResult
from ..parent_dispatch import dispatch_parents
from ..parent_status import take_write_lock
from ..ownership import OwnedQuerysetMixin, still_visible
from ..permissions import IsPerson
from ..unreal_gate import require_unreal_for
from ..renderers import get_strategy
from ..renderers.unreal_project_measurement import project_annotations
from ..serializers.project_cards import ProjectListQuerySerializer
from ..serializers.unreal_measurement import ProjectDetailSerializer
from ..services.accounts import lock_active_person
from ..services.animation_video_writes import Refused
from ..services.cancel_render import end_parents
from ..services.project_delete import delete_project
from ..services.render_records import record_exits
from ..services.row_locks import lock_own_rows
from ..services.sequence_discovery import settle_canceled_shots_jobs
from ..services.streaming_retry import warn_failed_second_tests
from .project_list import ProjectListMixin
from .project_pause_actions import ProjectPauseActionsMixin
from .project_renders import ProjectRendersMixin
from .unreal_measurement import UnrealMeasurementActionsMixin

logger = logging.getLogger(__name__)


def _lock_for_cancel(project, request):
    """Lock the Project row, then the project's Job rows by pk (issue #422); return the Unreal lock or ``None``.

    The lock order of a project delete (``project_delete``): Project, then Job rows ascending by pk,
    so a cancel-all and a delete queue behind one another instead of deadlocking on PostgreSQL/MySQL.
    Unreal takes the Project row through its strategy (``lock_project``); Blender locks it here.
    Run inside ``transaction.atomic()``.

    Raises:
        NotFound: the project was deleted meanwhile.
    """
    jobs = Job.objects.filter(
        asset_id__in=Asset.objects.filter(project=project).values('pk'),
        # Only the jobs the cancel changes: a finished job's row is also locked by the tile clean-up.
        status__in=[JobStatus.QUEUED, JobStatus.RENDERING],
    )
    try:
        locked = get_strategy(project.renderer).lock_for_write(project)
        if locked is None:
            take_write_lock(jobs)  # SQLite takes its write lock before anything is read
            if lock_own_rows(Project.objects.filter(pk=project.pk)).first() is None:
                raise Project.DoesNotExist
    except Project.DoesNotExist:
        raise NotFound() from None
    if not still_visible(Project, project.pk, request):  # the owner may have changed since the scoped read
        raise NotFound()
    list(lock_own_rows(jobs).order_by('pk').values_list('pk', flat=True))
    return locked


@extend_schema_view(
    list=extend_schema(tags=['Management UI'], parameters=[ProjectListQuerySerializer]),
    retrieve=extend_schema(tags=['Management UI']),
    create=extend_schema(tags=['Management UI']),
    update=extend_schema(tags=['Management UI']),
    partial_update=extend_schema(tags=['Management UI']),
    destroy=extend_schema(tags=['Management UI'], responses={
        204: OpenApiResponse(description="Deleted; the project's media folders are removed after commit."),
        404: OpenApiResponse(description='No such project (or it was deleted meanwhile).'),
        409: OpenApiResponse(description='{"error": "A render of this project is still running; cancel its jobs '
                                         'first."} or {"error": "A file of this project is still being built; '
                                         'try again when it is done."}')}),
    cancel_all_jobs=extend_schema(tags=['Management UI']),
)
class ProjectViewSet(
    ClientTokenScopeMixin, OwnedQuerysetMixin, ProjectListMixin, ProjectPauseActionsMixin,
    ProjectRendersMixin, UnrealMeasurementActionsMixin, viewsets.ModelViewSet,
):
    """
    API endpoint for creating, retrieving, and managing rendering projects.

    Projects serve as the top-level organizational entity for assets and jobs.
    Create-time rules (for Blender: at least one supported version must
    exist, and the default version is used when none is given) live in
    the renderer strategy and run from ``ProjectSerializer.create``.
    """
    permission_classes = [IsPerson]
    queryset = Project.objects.select_related('blender_version', 'owner').order_by('-created_at', 'pk')
    # Adds ``unreal_measurement`` and the project card (#859); nested ``project_details`` keep ProjectSerializer.
    serializer_class = ProjectDetailSerializer

    def get_queryset(self):
        """The ``unreal_measurement`` summary as subqueries: a list adds no query (FR-PM-7)."""
        return super().get_queryset().annotate(**project_annotations())

    def perform_create(self, serializer):
        """Lock the caller's user row, check it is still an active person, then insert owned by it (UR-OW-1)."""
        require_unreal_for(self.request, serializer.validated_data.get('renderer'))  # UR-DO-4
        self.check_client_create(serializer)
        with transaction.atomic():
            serializer.save(owner=lock_active_person(self.request.user))

    def perform_update(self, serializer):
        """UR-DO-4: changing an Unreal project needs the Unreal tick."""
        require_unreal_for(self.request, serializer.instance.renderer)
        super().perform_update(serializer)

    def destroy(self, request, *args, **kwargs):
        """VO-DEL-2: 204, 404 when the project is gone, 409 ``{"error": ...}`` while it is busy."""
        try:
            self.perform_destroy(self.get_object())
        except Refused as refused:
            return Response({'error': refused.message}, status=refused.status)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_destroy(self, instance):
        """Delete through ``services.project_delete.delete_project`` for every renderer (VO-DEL-2).

        Its locks come first (lock order for a renderer with measurement
        records, issue #287; Project, Job, ..., Animation rows for Blender),
        then the refusals, the delete and, on commit, the project's media
        folders.  A project deleted after ``get_object`` is a 404.

        Raises:
            NotFound: the project is gone.
            Refused: a job is RENDERING or a file is being built (409).
        """
        try:
            delete_project(instance.pk)
        except Project.DoesNotExist:
            raise NotFound() from None

    @action(detail=True, methods=['post'], url_path='cancel_all_jobs')
    def cancel_all_jobs(self, request, pk=None):
        """
        Cancel all QUEUED and RENDERING jobs for this project.

        Uses a single bulk update for efficiency and wraps the entire
        operation in a transaction. The TiledJobs and Animations of the
        canceled jobs become CANCELED with the same end time, as with
        their own cancel/; one whose tiles are being joined is finished.
        Unreal sequence versions are refreshed with their own rules.

        Returns:
            {"canceled": <count>} with the number of jobs affected.
        """
        project = self.get_object()

        with transaction.atomic():
            # Lock order: Project -> Job rows (by pk) -> SequenceDiscovery; ``locked`` is
            # the Unreal project lock, ``None`` for Blender.
            locked = _lock_for_cancel(project, request)
            # Bulk cancel all active jobs (their rows are locked above; on SQLite the
            # write lock was taken first, before anything was read).
            canceled_at = timezone.now()
            # ``asset_id__in`` (not ``asset__project``) keeps the status
            # predicate on the UPDATE's own table.  A joined filter compiles
            # to ``WHERE id IN (subquery with the status filter)``, and after
            # a lock wait PostgreSQL rechecks only ``id IN (...)``: a DONE
            # committed meanwhile would be overwritten with CANCELED.
            active = Job.objects.filter(
                asset_id__in=Asset.objects.filter(project=project).values('pk'),
                status__in=[JobStatus.QUEUED, JobStatus.RENDERING],
            )
            record_exits(active, RecordResult.CANCELED, ended_at=canceled_at)
            count = active.update(**canceled_fields(canceled_at))
            if count > 0 and locked is not None:
                # The UPDATE fires no signal: fail the discoveries of the
                # shots jobs canceled here (FR-SD-9, FR-SS-8), before any
                # submission is refreshed (... -> SequenceDiscovery ->
                # SequenceSubmission).
                settle_canceled_shots_jobs(project, canceled_at)
                warn_failed_second_tests(project=project, pilot_job__completed_at=canceled_at)
            if count > 0:
                # Only the parents of the jobs canceled here: the renders end
                # as CANCELED (#874), what is left is refreshed with the shared
                # rules (issue #219), sequence submissions included (FR-SS-8).
                # Child rows are already locked by the UPDATE, so lock order
                # (child -> parent) holds.
                dispatch_parents(end_parents(Job.objects.filter(
                    asset__project=project,
                    status=JobStatus.CANCELED,
                    completed_at=canceled_at,
                ).values_list(
                    'tiled_job_id', 'animation_id', 'animation_frame_id', 'sequence_submission_id',
                ).distinct(), canceled_at))

        logger.info(
            f"Canceled {count} jobs for project '{project.name}' "
            f"(ID: {project.id})."
        )
        return Response({"canceled": count})
