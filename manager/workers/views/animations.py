# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import logging
import os

from django.db import transaction
from django.db.models import Count, IntegerField, OuterRef, Prefetch, Subquery, Value
from django.db.models.functions import Coalesce
from ..ownership import OwnedFilterBackend, OwnedQuerysetMixin
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.response import Response

from .. import tiling
from ..client_token_scope import ClientTokenScopeMixin
from ..constants import CyclesFeatureSet, FORMAT_EXTENSIONS, RenderEngine, RenderSettings, TilingConfiguration
from ..models import Animation, AnimationFrame, AnimationFrameStatus, AnimationVideo, Job, JobStatus
from ..parent_dispatch import dispatch_animation
from ..permissions import IsPerson
from ..serializers import AnimationSerializer
from ..serializers.name_checks import insert_child_jobs
from ..serializers.validation_utils import blender_has_cycles_feature_set
from ..services.animation_delete import delete_animation
from ..services.animation_video_writes import insert_video
from ..services.assembly_recovery import retry_animation
from .animation_downloads import AnimationDownloadsMixin
from .cascade_actions import CascadeChildActionsMixin
from .priority_actions import PriorityActionsMixin

logger = logging.getLogger(__name__)


def _done_count(model, done_status):
    """The animation's ``model`` rows in ``done_status``, as a count subquery (0 when none)."""
    counted = model.objects.filter(animation=OuterRef('pk'), status=done_status).order_by().values(
        'animation').annotate(_n=Count('pk')).values('_n')
    return Coalesce(Subquery(counted, output_field=IntegerField()), Value(0))


@extend_schema_view(
    list=extend_schema(tags=['Management UI']),
    retrieve=extend_schema(tags=['Management UI']),
    create=extend_schema(tags=['Management UI']),
    update=extend_schema(tags=['Management UI']),
    partial_update=extend_schema(tags=['Management UI']),
    destroy=extend_schema(tags=['Management UI'], responses={
        204: None, 409: OpenApiResponse(description='{"error": "A video of this animation is still being built; ..."}')}),
    pause=extend_schema(tags=['Management UI']),
    unpause=extend_schema(tags=['Management UI']),
    requeue=extend_schema(tags=['Management UI']),
)
class AnimationViewSet(
    ClientTokenScopeMixin, OwnedQuerysetMixin, PriorityActionsMixin, AnimationDownloadsMixin,
    CascadeChildActionsMixin, viewsets.ModelViewSet,
):
    """
    API endpoint for creating and managing multi-frame animation jobs.

    A POST request to this endpoint will create a parent `Animation` object
    and automatically spawn a child `Job` for each frame in the sequence,
    or a grid of `Job`s for tiled animations.
    """
    permission_classes = [IsPerson]
    queryset = Animation.objects.all()
    serializer_class = AnimationSerializer
    filter_backends = [OwnedFilterBackend]
    filterset_fields = ['status', 'project']
    cascade_child_field = 'animation'
    priority_child_field = 'animation_id'

    def cascade_dispatch(self, parent_pk):
        dispatch_animation(parent_pk)

    def retry_assembly_of(self, parent_pk):
        return retry_animation(parent_pk)

    def get_queryset(self):
        # #399: one correlated count subquery per relation.  Two Count()s
        # over the joined 'jobs' and 'frames' multiplied each other (done
        # frames x tile jobs); a subquery is an index range scan on the
        # child's FK plus a status filter, with no GROUP BY on the animation row.
        return super().get_queryset().annotate(
            annotated_completed_jobs=_done_count(Job, JobStatus.DONE),
            annotated_completed_frames=_done_count(AnimationFrame, AnimationFrameStatus.DONE),
        ).select_related(
            'project', 'project__blender_version', 'asset', 'asset__project',
            'blender_version', 'asset__project__blender_version',
        ).prefetch_related(
            'frames', Prefetch('videos', queryset=AnimationVideo.objects.order_by('id')),
        ).order_by('-submitted_at')

    def destroy(self, request, *args, **kwargs):
        """Delete the animation with its rows locked in the shared order first (VO-VID lock rule)."""
        refused = delete_animation(self.get_object())
        if refused is not None:
            return Response({'error': refused.message}, status=refused.status)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @transaction.atomic
    def perform_create(self, serializer):
        """
        Spawns individual `Job` objects for each frame of the animation after the parent
        `Animation` object is created. Handles both standard and tiled animations.
        A client token's create is checked first (BA-MGR-6), since this method
        does not call ``super().perform_create``.
        """
        self.check_client_create(serializer)
        # VO-VID-3: the first video's settings become its own row, in this transaction.
        video_settings = serializer.validated_data.pop('video_settings', None)
        animation = serializer.save()
        if video_settings is not None:
            insert_video(animation, settings=video_settings)
        logger.info(f"Created new animation '{animation.name}' (ID: {animation.id}). Spawning jobs...")

        # Prepare the base render settings that will be injected into child jobs.
        base_render_settings = animation.render_settings.copy()
        base_render_settings[RenderSettings.RENDER_ENGINE] = animation.render_engine
        if not blender_has_cycles_feature_set(animation.effective_blender_version):
            # #244: Blender 5.0+ has no cycles.feature_set; send no key at all.
            base_render_settings.pop(RenderSettings.CYCLES_FEATURE_SET, None)
        elif animation.render_engine == RenderEngine.CYCLES and animation.cycles_feature_set != CyclesFeatureSet.SCENE:
            # Blender scenes SC-FM-3: SCENE keeps the scene's own feature set (no key).
            base_render_settings[RenderSettings.CYCLES_FEATURE_SET] = animation.cycles_feature_set

        jobs_to_create = []

        if animation.tiling_config == TilingConfiguration.NONE:
            # --- Standard Animation Job Spawning ---
            logger.info(f"Spawning standard frame jobs for animation '{animation.name}'.")
            for frame_num in range(animation.start_frame, animation.end_frame + 1, animation.frame_step):
                job = Job(
                    animation=animation,
                    name=f"{animation.name}_Frame_{frame_num:04d}",
                    asset=animation.asset,
                    output_file_pattern=animation.output_file_pattern,
                    start_frame=frame_num,
                    end_frame=frame_num,
                    blender_version=animation.blender_version,
                    render_engine=animation.render_engine,
                    render_device=animation.render_device,
                    cycles_feature_set=animation.cycles_feature_set,
                    render_settings=base_render_settings,
                    priority=animation.priority,
                )
                jobs_to_create.append(job)
        else:
            # --- Tiled Animation Job Spawning ---
            logger.info(
                f"Spawning tiled jobs for animation '{animation.name}' "
                f"with config {animation.tiling_config}"
            )
            tile_count_x, tile_count_y = animation.get_tile_counts()
            # Effective size (VO-TILE-6); AnimationSerializer.validate checked it.
            size_x, size_y = tiling.tiled_render_size(
                animation.render_settings.get(RenderSettings.RESOLUTION_X),
                animation.render_settings.get(RenderSettings.RESOLUTION_Y),
                animation.render_settings,
            )
            output_format = animation.render_settings.get(
                RenderSettings.IMAGE_FILE_FORMAT, 'PNG'
            )
            tile_ext = FORMAT_EXTENSIONS.get(output_format, '.png')

            for frame_num in range(animation.start_frame, animation.end_frame + 1, animation.frame_step):
                # Create the parent frame object to group the tiles
                anim_frame = AnimationFrame.objects.create(animation=animation, frame_number=frame_num)

                for y in range(tile_count_y):
                    for x in range(tile_count_x):
                        tile_render_settings = base_render_settings.copy()
                        # #392: whole-pixel edges, half-pixel borders, effective size.
                        tile_render_settings.update(tiling.tile_render_settings(
                            size_x, size_y, tile_count_x, tile_count_y, x, y,
                        ))

                        tile_output_dir = os.path.join("tiled_anim_frames", str(anim_frame.id))
                        output_pattern = os.path.join(
                            tile_output_dir, f"tile_{y}_{x}_####{tile_ext}"
                        )

                        job = Job(
                            animation=animation,
                            animation_frame=anim_frame,
                            name=f"{animation.name}_Frame_{frame_num:04d}_Tile_{y}_{x}",
                            asset=animation.asset,
                            output_file_pattern=output_pattern,
                            start_frame=frame_num,
                            end_frame=frame_num,
                            blender_version=animation.blender_version,
                            render_engine=animation.render_engine,
                            render_device=animation.render_device,
                            cycles_feature_set=animation.cycles_feature_set,
                            render_settings=tile_render_settings,
                            priority=animation.priority,
                        )
                        jobs_to_create.append(job)

        insert_child_jobs(animation.asset, jobs_to_create)
        logger.info(f"Successfully spawned {len(jobs_to_create)} jobs for animation ID {animation.id}.")
