# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializer for the TiledJob model (split out of ``jobs.py``).
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from ..constants import PILLOW_COMPATIBLE_FORMATS, RenderSettings
from ..models import Asset, JobStatus, Project, SupportedBlenderVersion, TiledJob
from ..ownership import OwnedRelatedField
from .assets import JobAssetSerializer
from .blender_versions import EffectiveBlenderVersionSerializer
from .fixed_after_creation import FixedAfterCreationMixin
from .job_assignment_fields import PriorityFieldsMixin
from .job_renderer import check_blender_scene, ensure_feature_supported
from .name_checks import UniqueNameMixin
from .projects import ProjectSerializer
from .render_estimates import TimeLeftMixin
from .validation_utils import validate_cycles_feature_set, validate_render_settings, validate_tiled_render


class TiledJobSerializer(
    FixedAfterCreationMixin, UniqueNameMixin, PriorityFieldsMixin, TimeLeftMixin, serializers.ModelSerializer,
):
    """
    Serializer for the `TiledJob` model.

    Includes calculated fields for progress and tile counts.
    """
    fixed_after_creation = (
        'project', 'asset_id', 'final_resolution_x', 'final_resolution_y', 'tile_count_x', 'tile_count_y',
        'blender_version', 'render_engine', 'render_device', 'cycles_feature_set', 'render_settings',
    )
    fixed_message = 'This cannot be changed after the jobs were made; create a new tiled job.'
    time_left_column = 'tiled_job_id'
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
        validators = []  # the name rule is checked by ``UniqueNameMixin`` (#879)
        fields = [
            'id', 'name', 'status', 'progress', 'total_tiles', 'completed_tiles',
            'project', 'project_details', 'asset', 'asset_id',
            'final_resolution_x', 'final_resolution_y', 'tile_count_x', 'tile_count_y',
            'blender_version', 'effective_blender_version',
            'render_engine', 'render_device', 'cycles_feature_set',
            'render_settings',
            'submitted_at', 'completed_at', 'total_render_time_seconds',
            'output_file', 'thumbnail', 'error_message', 'priority',
            'estimated_seconds_left',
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
        if self.instance is not None:
            return data  # everything checked below is fixed by now (#646)
        if project and asset and asset.project != project:
            raise serializers.ValidationError(
                "The selected Asset does not belong to the selected Project."
            )
        check_blender_scene(asset, data, request=self.context.get('request'))
        validate_cycles_feature_set(data)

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
        # #392: the tiles must be placeable.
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
