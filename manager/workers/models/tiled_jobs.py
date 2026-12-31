# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The tiled job: one image cut into tiles (its tile jobs are ``jobs.Job``)."""

import uuid

from django.core.exceptions import ValidationError
from django.core.validators import MinLengthValidator
from django.db import models
from django.utils import timezone

from ..constants import CyclesFeatureSet, JobPriority, RenderDevice, RenderEngine
from ..constants_names import JOB_NAME_TYPED_LENGTH
from .projects import Asset
from .upload_paths import thumbnail_upload_path, tiled_job_output_upload_path


class TiledJobStatus(models.TextChoices):
    QUEUED = 'QUEUED', 'Queued'
    RENDERING = 'RENDERING', 'Rendering'
    ASSEMBLING = 'ASSEMBLING', 'Assembling'
    DONE = 'DONE', 'Done'
    ERROR = 'ERROR', 'Error'
    CANCELED = 'CANCELED', 'Canceled'


class TiledJob(models.Model):
    """
    Represents a single, high-resolution image render that is split into multiple tiles.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey('workers.Project', on_delete=models.CASCADE, related_name='tiled_jobs')
    name = models.CharField(
        max_length=JOB_NAME_TYPED_LENGTH,
        validators=[MinLengthValidator(4)]
    )
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='tiled_jobs')
    final_resolution_x = models.IntegerField()
    final_resolution_y = models.IntegerField()
    tile_count_x = models.IntegerField(default=4)
    tile_count_y = models.IntegerField(default=4)
    status = models.CharField(max_length=50, choices=TiledJobStatus.choices, default=TiledJobStatus.QUEUED)
    submitted_at = models.DateTimeField(default=timezone.now)
    priority = models.PositiveSmallIntegerField(
        choices=JobPriority.choices, default=JobPriority.NORMAL, db_default=JobPriority.NORMAL,
        help_text="Poll order, highest first; changed through the priority action.",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    blender_version = models.ForeignKey(
        'workers.SupportedBlenderVersion',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='tiled_jobs',
        help_text="Optional version override; inherits from project when null.",
    )
    render_engine = models.CharField(max_length=50, choices=RenderEngine.choices, default=RenderEngine.CYCLES)
    render_device = models.CharField(max_length=10, choices=RenderDevice.choices, default=RenderDevice.ANY)
    cycles_feature_set = models.CharField(max_length=50, choices=CyclesFeatureSet.choices, default=CyclesFeatureSet.SCENE)
    render_settings = models.JSONField(default=dict, blank=True, help_text="Global render settings for all tiles.")
    total_render_time_seconds = models.IntegerField(default=0)
    output_file = models.FileField(upload_to=tiled_job_output_upload_path, null=True, blank=True,
                                   help_text="The final, assembled output image.", max_length=512)
    thumbnail = models.ImageField(upload_to=thumbnail_upload_path, null=True, blank=True,
                                  help_text="A preview thumbnail of the final assembled image.", max_length=512)
    error_message = models.TextField(
        blank=True, default='',
        help_text="Why the tiled job is in ERROR (failed tiles or assembly failure).",
    )

    @property
    def effective_blender_version(self):
        """Return explicit override or inherit from project."""
        return self.blender_version or self.asset.project.blender_version

    def clean(self):
        if self.tile_count_x <= 0:
            raise ValidationError({
                'tile_count_x': 'tile_count_x must be a positive integer.'
            })
        if self.tile_count_y <= 0:
            raise ValidationError({
                'tile_count_y': 'tile_count_y must be a positive integer.'
            })

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['-submitted_at']
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'name'],
                name='unique_tiledjob_name_per_project'
            ),
        ]
