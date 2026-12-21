# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializers for the Job and TiledJob models, including status transition validation.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from ..models import Animation, Job, TiledJob, JobStatus, Asset, Project, SupportedBlenderVersion
from ..ownership import OwnedRelatedField
from ..constants import PILLOW_COMPATIBLE_FORMATS, RenderSettings
from .projects import ProjectSerializer
from .assets import JobAssetSerializer
from .blender_versions import EffectiveBlenderVersionSerializer
from .job_assignment_fields import JobAssignmentFieldsMixin, PriorityFieldsMixin
from .job_renderer import JobRendererFieldsMixin, check_blender_scene, ensure_feature_supported
# ``validate_output_pattern_extension`` is looked up here by the Blender
# strategy at call time: tests patch it on this module (#217 races).
from .validation_utils import (  # noqa: F401
    validate_cycles_feature_set, validate_output_pattern_extension, validate_render_settings,
    validate_tiled_render,
)

# Valid job status transitions: QUEUED->RENDERING->DONE/ERROR/CANCELED
VALID_STATUS_TRANSITIONS = {
    JobStatus.QUEUED: [JobStatus.RENDERING, JobStatus.CANCELED],
    JobStatus.RENDERING: [JobStatus.DONE, JobStatus.ERROR, JobStatus.CANCELED],
    JobStatus.ERROR: [JobStatus.QUEUED],
    JobStatus.DONE: [],
    JobStatus.CANCELED: [JobStatus.QUEUED],
}


class TiledJobSerializer(PriorityFieldsMixin, serializers.ModelSerializer):
    """
    Serializer for the `TiledJob` model.

    Includes calculated fields for progress and tile counts.
    """
    progress = serializers.SerializerMethodField(
        help_text="Human-readable progress string (e.g., '3 of 10 tiles complete')."
    )
    total_tiles = serializers.SerializerMethodField(
        help_text="The total number of tiles in the job."
    )
    completed_tiles = serializers.SerializerMethodField(
        help_text="The number of tiles that are in a 'DONE' status."
    )

    project = OwnedRelatedField(queryset=Project.objects.all())
    project_details = ProjectSerializer(source='project', read_only=True)
    asset = JobAssetSerializer(read_only=True)
    asset_id = OwnedRelatedField(queryset=Asset.objects.all(), source='asset', write_only=True)
    blender_version = serializers.PrimaryKeyRelatedField(
        queryset=SupportedBlenderVersion.objects.all(),
        required=False, allow_null=True,
    )
    effective_blender_version = EffectiveBlenderVersionSerializer(read_only=True)

    class Meta:
        model = TiledJob
        fields = [
            'id', 'name', 'status', 'progress', 'total_tiles', 'completed_tiles',
            'project', 'project_details', 'asset', 'asset_id',
            'final_resolution_x', 'final_resolution_y', 'tile_count_x', 'tile_count_y',
            'blender_version', 'effective_blender_version',
            'render_engine', 'render_device', 'cycles_feature_set',
            'render_settings',
            'submitted_at', 'completed_at', 'total_render_time_seconds',
            'output_file', 'thumbnail', 'error_message', 'priority',
        ]
        read_only_fields = (
            'id', 'status', 'progress', 'total_tiles', 'completed_tiles',
            'submitted_at', 'completed_at', 'total_render_time_seconds',
            'asset', 'project_details', 'output_file', 'thumbnail',
            'effective_blender_version', 'error_message',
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
        that model-level constraints (tile counts) are satisfied, and that the
        output format is Pillow-compatible (required for tile assembly).
        """
        data = super().validate(data)
        project = data.get('project')
        asset = data.get('asset')
        ensure_feature_supported(
            asset or getattr(self.instance, 'asset', None), 'tiled_job',
        )
        if project and asset and asset.project != project:
            raise serializers.ValidationError(
                "The selected Asset does not belong to the selected Project."
            )
        check_blender_scene(asset, data, self.instance, self.context.get('request'))
        validate_cycles_feature_set(data, self.instance)

        # Validate format is Pillow-compatible for tiled rendering
        render_settings = data.get('render_settings') or {}
        file_format = render_settings.get(
            RenderSettings.IMAGE_FILE_FORMAT, 'PNG'
        )
        if file_format not in PILLOW_COMPATIBLE_FORMATS:
            allowed = ', '.join(sorted(PILLOW_COMPATIBLE_FORMATS))
            raise serializers.ValidationError(
                f"Output format '{file_format}' is not supported for "
                f"tiled rendering. Tiled jobs support: {allowed}."
            )

        # Run model-level clean() validation
        instance = TiledJob(**data)
        try:
            instance.clean()
        except DjangoValidationError as e:
            raise serializers.ValidationError(e.message_dict)
        if self.instance is None:
            # #392: tiles are spawned only on create.
            validate_tiled_render(
                instance.final_resolution_x, instance.final_resolution_y, instance.render_settings,
                (instance.tile_count_x, instance.tile_count_y),
            )

        return data

    def get_total_tiles(self, obj):
        """
        Calculates the total number of tiles for the job.
        """
        return obj.tile_count_x * obj.tile_count_y

    def get_completed_tiles(self, obj):
        """
        Counts the number of completed child jobs. Prefers annotated
        count from the queryset to avoid N+1 queries.
        """
        annotated = getattr(obj, 'annotated_completed_tiles', None)
        if annotated is not None:
            return annotated
        return obj.jobs.filter(status=JobStatus.DONE).count()

    def get_progress(self, obj):
        """
        Generates a human-readable progress string for the tiled job.
        """
        completed = self.get_completed_tiles(obj)
        total = self.get_total_tiles(obj)
        if total == 0:
            return "0 of 0 tiles complete"
        return f"{completed} of {total} tiles complete"


class JobSerializer(JobRendererFieldsMixin, JobAssignmentFieldsMixin, serializers.ModelSerializer):
    """
    Serializer for the `Job` model.

    This serializer is used by the API for creating, viewing, and updating jobs.
    It includes read-only fields for human-readable status and worker hostname.
    Fields updated by the worker agent during its lifecycle (e.g., `assigned_worker`,
    `started_at`, `completed_at`, `last_output`, `error_message`) are now
    writable to allow status updates via PATCH requests.
    """
    assigned_worker_hostname = serializers.CharField(
        source='assigned_worker.hostname', read_only=True,
        help_text="The hostname of the worker assigned to this job."
    )
    assigned_worker_name = serializers.CharField(
        source='assigned_worker.name', read_only=True,
        help_text="The name of the worker assigned to this job."
    )
    status_display = serializers.CharField(
        source='get_status_display', read_only=True,
        help_text="The human-readable status of the job."
    )
    asset = JobAssetSerializer(read_only=True)
    asset_id = OwnedRelatedField(queryset=Asset.objects.select_related('project'), source='asset', write_only=True)
    animation = OwnedRelatedField(queryset=Animation.objects.all(), required=False, allow_null=True)
    blender_version = serializers.PrimaryKeyRelatedField(
        queryset=SupportedBlenderVersion.objects.all(),
        required=False, allow_null=True,
    )
    # ``allow_null`` marks the schema only (null for Unreal jobs).
    effective_blender_version = EffectiveBlenderVersionSerializer(read_only=True, allow_null=True)

    def validate_render_settings(self, value):
        """Validate render_settings field values."""
        return validate_render_settings(value)

    def validate_status(self, value):
        """
        Enforce valid job status transitions.

        Only fires on updates (when self.instance exists). Rejects any
        transition not defined in VALID_STATUS_TRANSITIONS. Also blocks
        QUEUED -> RENDERING when the job is paused.
        """
        if self.instance is not None:
            current_status = self.instance.status
            allowed = VALID_STATUS_TRANSITIONS.get(current_status, [])
            if value not in allowed:
                raise serializers.ValidationError(
                    f"Invalid status transition from {current_status} to {value}."
                )
            if (current_status == JobStatus.QUEUED
                    and value == JobStatus.RENDERING
                    and self.instance.is_paused):
                raise serializers.ValidationError(
                    "Cannot start rendering a paused job."
                )
        return value

    def validate(self, data):
        """Renderer checks, the strategy's rules (Blender: pattern extension), then the scene (SC-UP-6/7)."""
        data = super().validate(self.validate_for_renderer(data))
        check_blender_scene(None, data, self.instance, self.context.get('request'))
        return data

    class Meta:
        model = Job
        fields = [
            'id',
            'name',
            'asset',
            'asset_id',
            'output_file_pattern',
            'renderer',
            'engine_build',
            'routing_note',
            'unreal_kind',
            'unreal_machine_results',
            'unreal_machines',
            'sequence_submission',
            'unreal_lead_in_frames',
            'start_frame',
            'end_frame',
            'status',
            'status_display',
            'is_paused',
            'assigned_worker',
            'assigned_worker_hostname',
            'assigned_worker_name',
            'animation',
            'tiled_job',
            'animation_frame',
            'submitted_at',
            'started_at',
            'completed_at',
            'blender_version',
            'effective_blender_version',
            'render_engine',
            'render_device',
            'cycles_feature_set',
            'render_settings',
            'last_output',
            'error_message',
            'render_time_seconds',
            'output_file',
            'thumbnail',
            'scene_guard',
        ] + list(JobAssignmentFieldsMixin.FIELD_NAMES)
        read_only_fields = [
            'submitted_at',
            'status_display',
            'is_paused',
            'assigned_worker_hostname',
            'assigned_worker_name',
            'asset',
            'output_file',
            'thumbnail',
            'tiled_job',
            'animation_frame',
            'assigned_worker',
            'effective_blender_version',
            'renderer',
            'routing_note',
        ]
        extra_kwargs = {
            'status': {'required': False},
            'animation': {'required': False},
            'render_time_seconds': {'required': False},
            'render_settings': {'required': False},
            'started_at': {'required': False},
            'completed_at': {'required': False},
            'last_output': {'required': False},
            'error_message': {'required': False},
        }
