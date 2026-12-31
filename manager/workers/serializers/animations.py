# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializers for the Animation and AnimationFrame models.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from ..models import (
    Animation, AnimationFrame, Asset, Project, JobStatus,
    SupportedBlenderVersion,
)
from ..constants import PILLOW_COMPATIBLE_FORMATS, RenderSettings, TilingConfiguration
from ..job_cap import animation_job_count, check_job_cap, frame_count
from ..ownership import OwnedRelatedField
from .projects import ProjectSerializer
from .assets import JobAssetSerializer
from .blender_versions import EffectiveBlenderVersionSerializer
from .fixed_after_creation import FixedAfterCreationMixin
from .job_assignment_fields import PriorityFieldsMixin
from .render_estimates import TimeLeftMixin
from .output_pattern import validate_output_pattern_location
from .job_renderer import check_blender_scene, ensure_feature_supported
from .name_checks import UniqueNameMixin
from .validation_utils import (
    validate_cycles_feature_set, validate_output_pattern_extension, validate_render_settings,
    validate_tiled_render,
)
from .animation_videos import AnimationVideoSerializer, validated_video_settings
from .video_settings_validation import raise_video_settings_immutable


def _validate_tiled_animation(animation):
    """#392: a tiled animation's tiles must be placeable (create only)."""
    if animation.tiling_config == TilingConfiguration.NONE:
        return
    render_settings = animation.render_settings or {}
    try:
        tile_counts = animation.get_tile_counts()
    except ValueError as exc:
        raise serializers.ValidationError(str(exc))
    validate_tiled_render(
        render_settings.get(RenderSettings.RESOLUTION_X),
        render_settings.get(RenderSettings.RESOLUTION_Y),
        render_settings, tile_counts,
    )


class AnimationFrameSerializer(serializers.ModelSerializer):
    """
    Serializer for the individual, assembled frames of a tiled animation.
    """
    class Meta:
        model = AnimationFrame
        fields = [
            'id', 'frame_number', 'status', 'output_file', 'thumbnail',
            'render_time_seconds', 'error_message',
        ]


class AnimationSerializer(
    FixedAfterCreationMixin, UniqueNameMixin, PriorityFieldsMixin, TimeLeftMixin, serializers.ModelSerializer,
):
    """
    Serializer for the `Animation` model.

    This serializer includes custom fields to report progress and links to the
    child `AnimationFrame` objects for tiled animations.
    """
    fixed_after_creation = (
        'project', 'asset_id', 'output_file_pattern', 'start_frame', 'end_frame', 'frame_step',
        'blender_version', 'render_engine', 'render_device', 'cycles_feature_set',
        'render_settings', 'tiling_config',
    )
    fixed_message = 'This cannot be changed after the jobs were made; create a new animation.'
    time_left_column = 'animation_id'
    progress = serializers.SerializerMethodField(
        help_text="Human-readable progress string (e.g., '3 of 10 frames complete')."
    )
    total_frames = serializers.SerializerMethodField(
        help_text="The total number of frames in the animation."
    )
    completed_frames = serializers.SerializerMethodField(
        help_text="The number of frames that are in a 'DONE' status."
    )
    frames = AnimationFrameSerializer(
        many=True, read_only=True,
        help_text="List of child frames for tiled animations."
    )

    project = OwnedRelatedField(queryset=Project.objects.all())
    project_details = ProjectSerializer(source='project', read_only=True)
    # D-M3: the slim asset (SC-UP-9); the scene read is on /api/assets/<id>/.
    asset = JobAssetSerializer(read_only=True)
    asset_id = OwnedRelatedField(queryset=Asset.objects.all(), source='asset', write_only=True)
    blender_version = serializers.PrimaryKeyRelatedField(
        queryset=SupportedBlenderVersion.objects.all(),
        required=False, allow_null=True,
    )
    effective_blender_version = EffectiveBlenderVersionSerializer(read_only=True)
    # VO-VID-3: the first video's settings, write-only and on create only;
    # perform_create pops them and makes the AnimationVideo row.
    video_settings = serializers.JSONField(
        write_only=True, required=False, allow_null=True,
        help_text="Settings of a first video, made once every frame is done (create only).",
    )
    videos = AnimationVideoSerializer(many=True, read_only=True)

    class Meta:
        model = Animation
        validators = []  # the name rule is checked by ``UniqueNameMixin`` (#879)
        fields = [
            'id', 'name', 'status', 'progress', 'total_frames', 'completed_frames',
            'project', 'project_details', 'asset', 'asset_id', 'output_file_pattern',
            'start_frame', 'end_frame', 'frame_step',
            'blender_version', 'effective_blender_version',
            'render_engine', 'render_device', 'cycles_feature_set',
            'render_settings', 'tiling_config',
            'submitted_at', 'completed_at',
            'total_render_time_seconds', 'thumbnail', 'frames',
            'video_settings', 'videos',
            'error_message', 'priority', 'estimated_seconds_left',
        ]
        read_only_fields = (
            'status', 'progress', 'total_frames', 'completed_frames',
            'submitted_at', 'completed_at',
            'total_render_time_seconds', 'asset', 'project_details',
            'thumbnail', 'frames', 'effective_blender_version',
            'videos', 'error_message',
        )
        extra_kwargs = {
            'project': {'write_only': True}
        }

    def validate_render_settings(self, value):
        """Validate render_settings field values."""
        return validate_render_settings(value)

    def validate(self, data):
        """
        Custom validation to ensure the selected `Asset` belongs to the `Project`,
        that model-level constraints (frame range, frame step) are satisfied,
        that tiled animations use Pillow-compatible output formats, and that
        video_settings are valid when provided.
        """
        data = super().validate(data)
        project = data.get('project')
        asset = data.get('asset')
        ensure_feature_supported(
            asset or getattr(self.instance, 'asset', None), 'animation',
        )
        if self.instance is not None:
            # Everything checked below is fixed by now (#646). VO-VID-3: an update never carries video
            # settings (a PATCH writes no video row); POST /api/animation-videos/ makes another video.
            if 'video_settings' in data:
                raise_video_settings_immutable()
            return data
        if project and asset and asset.project != project:
            raise serializers.ValidationError(
                "The selected Asset does not belong to the selected Project."
            )
        check_blender_scene(asset, data, request=self.context.get('request'))
        validate_cycles_feature_set(data)

        validate_output_pattern_location(data)  # UR-SC-1
        # Validate output_file_pattern extension matches format
        validate_output_pattern_extension(data)

        # Validate format is Pillow-compatible for tiled animations
        tiling_config = data.get('tiling_config', 'NONE')
        render_settings = data.get('render_settings') or {}
        file_format = render_settings.get(
            RenderSettings.IMAGE_FILE_FORMAT, 'PNG'
        )
        if tiling_config != 'NONE':
            if file_format not in PILLOW_COMPATIBLE_FORMATS:
                allowed = ', '.join(sorted(PILLOW_COMPATIBLE_FORMATS))
                raise serializers.ValidationError(
                    f"Output format '{file_format}' is not supported for "
                    f"tiled rendering. Tiled jobs support: {allowed}."
                )

        # FFmpeg ready, the format, the settings and the rate (VO-RATE-1),
        # expanded as stored on the AnimationVideo row.
        if data.get('video_settings') is not None:
            data['video_settings'] = validated_video_settings(data['video_settings'], file_format)

        instance = Animation(**{key: value for key, value in data.items() if key != 'video_settings'})
        try:
            instance.clean()
        except DjangoValidationError as e:
            raise serializers.ValidationError(e.message_dict)
        _validate_tiled_animation(instance)
        check_job_cap(animation_job_count(instance))  # UR-DO-5

        return data

    def get_total_frames(self, obj):
        """
        Calculates the total number of frames in the animation,
        accounting for frame_step.
        """
        return frame_count(obj.start_frame, obj.end_frame, obj.frame_step)

    def get_completed_frames(self, obj):
        """
        Counts the number of completed frames. Prefers annotated counts
        from the queryset to avoid N+1 queries, falling back to a direct
        query when annotations are not present.
        """
        if obj.tiling_config != 'NONE':
            annotated = getattr(obj, 'annotated_completed_frames', None)
            if annotated is not None:
                return annotated
            return obj.frames.filter(status='DONE').count()
        annotated = getattr(obj, 'annotated_completed_jobs', None)
        if annotated is not None:
            return annotated
        return obj.jobs.filter(status=JobStatus.DONE).count()

    def get_progress(self, obj):
        """
        Generates a human-readable string representing the progress of the animation.
        """
        completed = self.get_completed_frames(obj)
        total = self.get_total_frames(obj)
        if total == 0:
            return "0 of 0 frames complete"
        return f"{completed} of {total} frames complete"
