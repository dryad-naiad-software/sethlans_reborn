# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializers for the Job and TiledJob models, including status transition validation.
"""

from rest_framework import serializers
from ..job_transitions import VALID_STATUS_TRANSITIONS
from ..models import Job, JobStatus, Asset, SupportedBlenderVersion
from ..ownership import OwnedRelatedField
from .assets import JobAssetSerializer
from .blender_versions import EffectiveBlenderVersionSerializer
from .fixed_after_creation import FixedValuesMixin
from .job_assignment_fields import JobAssignmentFieldsMixin
from .job_output import LAST_OUTPUT_HELP, LastOutputFieldMixin
from .job_renderer import JobRendererFieldsMixin, check_blender_scene
from .machine_facts import JobMachineFactsMixin
from .name_checks import TypedJobNameLength, UniqueNameMixin
from .render_estimates import JobEstimateMixin
from .rendered_on import FIELD_NAMES as RENDERED_ON_FIELDS, JobRenderedOnMixin
# ``validate_output_pattern_extension`` is looked up here by the Blender
# strategy at call time: tests patch it on this module (#217 races).
from .validation_utils import (  # noqa: F401
    validate_cycles_feature_set, validate_output_pattern_extension, validate_render_settings,
    validate_tiled_render,
)

ONLY_A_CLAIM_STARTS = "A job starts rendering only when a machine claims it."


class JobSerializer(
    FixedValuesMixin, JobMachineFactsMixin, JobRenderedOnMixin, LastOutputFieldMixin, JobEstimateMixin,
    JobRendererFieldsMixin, UniqueNameMixin, JobAssignmentFieldsMixin, serializers.ModelSerializer,
):
    """
    Serializer for the `Job` model.

    This serializer is used by the API for creating, viewing, and updating jobs.
    It includes read-only fields for human-readable status and worker hostname.
    Fields updated by the worker agent during its lifecycle (e.g., `assigned_worker`,
    `started_at`, `last_output`, `error_message`) are now
    writable to allow status updates via PATCH requests. `completed_at` is noted by
    the manager when the job finishes; a value that is sent is ignored.
    """
    name_scope = 'asset'
    # #643: no ``max_length`` here; the column also holds the longer names of child jobs.
    name = serializers.CharField(
        min_length=4, validators=[TypedJobNameLength()],
        help_text=Job._meta.get_field('name').help_text,
    )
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
    blender_version = serializers.PrimaryKeyRelatedField(
        queryset=SupportedBlenderVersion.objects.all(),
        required=False, allow_null=True,
    )
    # ``allow_null`` marks the schema only (null for Unreal jobs).
    effective_blender_version = EffectiveBlenderVersionSerializer(read_only=True, allow_null=True)

    def validate_render_settings(self, value):
        """Validate render_settings field values."""
        return validate_render_settings(value)

    def validate_name(self, value):
        """A tile job keeps its name: assembly takes the tile's place from it (#644)."""
        job = self.instance
        if job is not None and value != job.name and (job.tiled_job_id or job.animation_frame_id):
            raise serializers.ValidationError("The name of a tile job cannot be changed.")
        return value

    def validate_status(self, value):
        """
        Enforce valid job status transitions.

        RENDERING is refused on create and update: only a worker's claim
        starts a job, since a job set to RENDERING without a machine is
        never taken back (#900). On updates, any other transition not
        defined in VALID_STATUS_TRANSITIONS is rejected too.
        """
        current_status = self.instance.status if self.instance is not None else None
        if value == JobStatus.RENDERING and current_status != JobStatus.RENDERING:
            raise serializers.ValidationError(ONLY_A_CLAIM_STARTS)
        if self.instance is not None:
            allowed = VALID_STATUS_TRANSITIONS.get(current_status, [])
            if value not in allowed:
                raise serializers.ValidationError(
                    f"Invalid status transition from {current_status} to {value}."
                )
        return value

    def validate(self, data):
        """Renderer checks, the strategy's rules (Blender: pattern extension), then the scene (SC-UP-6/7)."""
        data = super().validate(self.validate_for_renderer(data))
        check_blender_scene(None, data, self.instance, self.context.get('request'))
        return data

    #: #655: what a frame or tile job copied from its animation or tiled job.
    fixed_after_creation = (
        'asset_id', 'start_frame', 'end_frame', 'output_file_pattern', 'render_settings',
        'blender_version', 'render_engine', 'render_device', 'cycles_feature_set',
    )
    fixed_message = 'This job belongs to an animation or tiled job; its values cannot be changed.'

    def values_are_fixed(self):
        return bool(self.instance.animation_id or self.instance.tiled_job_id)

    class Meta:
        model = Job
        validators = []  # the name rule is checked by ``UniqueNameMixin`` (#879)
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
            'claim_generation',
            'estimated_percent',
            *RENDERED_ON_FIELDS,
        ] + list(JobAssignmentFieldsMixin.FIELD_NAMES)
        read_only_fields = [
            'submitted_at',
            'completed_at',
            'status_display',
            'is_paused',
            'assigned_worker_hostname',
            'assigned_worker_name',
            'asset',
            'output_file',
            'thumbnail',
            'animation',
            'tiled_job',
            'animation_frame',
            'assigned_worker',
            'effective_blender_version',
            'renderer',
            'routing_note',
            'claim_generation',
        ]
        extra_kwargs = {
            'status': {'required': False},
            'render_time_seconds': {'required': False},
            'render_settings': {'required': False},
            'started_at': {'required': False},
            'completed_at': {'help_text': "When the job finished, by the manager's clock; set by the manager."},
            'last_output': {'required': False, 'help_text': LAST_OUTPUT_HELP},
            'error_message': {'required': False},
        }
