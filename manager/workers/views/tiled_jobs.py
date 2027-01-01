# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import logging
import os

from django.db import transaction
from django.db.models import Count, Q
from ..ownership import OwnedFilterBackend, OwnedQuerysetMixin
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets

from .. import tiling
from ..constants import CyclesFeatureSet, FORMAT_EXTENSIONS, RenderEngine, RenderSettings
from ..models import Job, JobStatus, TiledJob
from ..parent_dispatch import dispatch_tiled_job
from ..permissions import IsPerson
from ..serializers import TiledJobSerializer
from ..serializers.name_checks import insert_child_jobs
from ..serializers.validation_utils import blender_has_cycles_feature_set
from ..services.assembly_recovery import retry_tiled_job
from ..services.deleted_files import remove_with_rows
from ..services.render_records import lock_and_record_deleted
from .cascade_actions import CascadeChildActionsMixin
from .priority_actions import PriorityActionsMixin

logger = logging.getLogger(__name__)


@extend_schema_view(
    list=extend_schema(tags=['Management UI']),
    retrieve=extend_schema(tags=['Management UI']),
    create=extend_schema(tags=['Management UI']),
    update=extend_schema(tags=['Management UI']),
    partial_update=extend_schema(tags=['Management UI']),
    destroy=extend_schema(tags=['Management UI']),
    pause=extend_schema(tags=['Management UI']),
    unpause=extend_schema(tags=['Management UI']),
    requeue=extend_schema(tags=['Management UI']),
)
class TiledJobViewSet(OwnedQuerysetMixin, PriorityActionsMixin, CascadeChildActionsMixin, viewsets.ModelViewSet):
    """
    API endpoint for creating and managing Tiled Render jobs.

    A POST request to this endpoint will create a parent `TiledJob` object and
    automatically spawn a child `Job` for each tile in the specified grid.
    These tile jobs contain the necessary render border overrides.
    """
    permission_classes = [IsPerson]
    queryset = TiledJob.objects.all()
    serializer_class = TiledJobSerializer
    filter_backends = [OwnedFilterBackend]
    filterset_fields = ['status', 'project']
    cascade_child_field = 'tiled_job'
    priority_child_field = 'tiled_job_id'

    def cascade_dispatch(self, parent_pk):
        dispatch_tiled_job(parent_pk)

    def retry_assembly_of(self, parent_pk):
        return retry_tiled_job(parent_pk)

    def get_queryset(self):
        return super().get_queryset().annotate(
            annotated_completed_tiles=Count(
                'jobs', filter=Q(jobs__status=JobStatus.DONE)
            ),
        ).select_related(
            'project', 'project__blender_version', 'asset', 'asset__project',
            'blender_version', 'asset__project__blender_version',
        ).order_by('-submitted_at')

    @transaction.atomic
    def perform_destroy(self, instance):
        """Delete the render, its jobs and their files (#929); a tile that renders gets its line in the history
        first (#885)."""
        tiles = Job.objects.filter(tiled_job=instance.pk)
        lock_and_record_deleted(tiles)
        remove_with_rows(TiledJob.objects.filter(pk=instance.pk), tiles)
        instance.delete()

    @transaction.atomic
    def perform_create(self, serializer):
        """
        Spawns individual `Job` objects for each tile of the render after the parent
        `TiledJob` object is created.
        """
        tiled_job = serializer.save()
        logger.info(f"Created new TiledJob '{tiled_job.name}' (ID: {tiled_job.id}). Spawning tile jobs...")

        # Prepare the base render settings that will be injected into child jobs.
        base_render_settings = tiled_job.render_settings.copy()
        base_render_settings[RenderSettings.RENDER_ENGINE] = tiled_job.render_engine
        if not blender_has_cycles_feature_set(tiled_job.effective_blender_version):
            # #244: Blender 5.0+ has no cycles.feature_set; send no key at all.
            base_render_settings.pop(RenderSettings.CYCLES_FEATURE_SET, None)
        elif tiled_job.render_engine == RenderEngine.CYCLES and tiled_job.cycles_feature_set != CyclesFeatureSet.SCENE:
            # Blender scenes SC-FM-3: SCENE keeps the scene's own feature set (no key).
            base_render_settings[RenderSettings.CYCLES_FEATURE_SET] = tiled_job.cycles_feature_set

        jobs_to_create = []
        tile_count_x = tiled_job.tile_count_x
        tile_count_y = tiled_job.tile_count_y
        # Effective size (VO-TILE-6); TiledJobSerializer.validate checked it.
        size_x, size_y = tiling.tiled_render_size(
            tiled_job.final_resolution_x, tiled_job.final_resolution_y,
            tiled_job.render_settings,
        )

        tile_output_dir = os.path.join("tiled_jobs", str(tiled_job.id))
        output_format = tiled_job.render_settings.get(
            RenderSettings.IMAGE_FILE_FORMAT, 'PNG'
        )
        tile_ext = FORMAT_EXTENSIONS.get(output_format, '.png')

        for y in range(tile_count_y):
            for x in range(tile_count_x):
                tile_render_settings = base_render_settings.copy()
                # #392: whole-pixel edges, half-pixel borders, effective size.
                tile_render_settings.update(tiling.tile_render_settings(
                    size_x, size_y, tile_count_x, tile_count_y, x, y,
                ))

                output_pattern = os.path.join(
                    tile_output_dir, f"tile_{y}_{x}_####{tile_ext}"
                )

                job = Job(
                    tiled_job=tiled_job,
                    name=f"{tiled_job.name}_Tile_{y}_{x}",
                    asset=tiled_job.asset,
                    output_file_pattern=output_pattern,
                    start_frame=1,
                    end_frame=1,
                    blender_version=tiled_job.blender_version,
                    render_engine=tiled_job.render_engine,
                    render_device=tiled_job.render_device,
                    cycles_feature_set=tiled_job.cycles_feature_set,
                    render_settings=tile_render_settings,
                    priority=tiled_job.priority,
                )
                jobs_to_create.append(job)

        insert_child_jobs(tiled_job.asset, jobs_to_create)
        logger.info(f"Successfully spawned {len(jobs_to_create)} tile jobs for TiledJob ID {tiled_job.id}.")
