# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import uuid
from django.db import models
from django.utils import timezone
from django.core.validators import MinLengthValidator
from django.core.exceptions import ValidationError
from shared.unreal.validation import target_sha256

from ..constants import RenderEngine, CyclesFeatureSet, RenderDevice, Renderer, UnrealKind, JobPriority
from ..constants_names import JOB_NAME_COLUMN_LENGTH, JOB_NAME_TYPED_LENGTH
from ..constants_sequence import DRAFT_KEY, RESOLUTION_KEY, SHOT_SET_KEY
from .upload_paths import job_output_upload_path, tiled_job_output_upload_path, thumbnail_upload_path
from .projects import Asset
from .renderer_constraints import JOB_KIND_CONSISTENT, JOB_RENDERER_BUILD_CONSISTENT
from .workers import Worker


class JobStatus(models.TextChoices):
    QUEUED = 'QUEUED', 'Queued'
    RENDERING = 'RENDERING', 'Rendering'
    DONE = 'DONE', 'Done'
    ERROR = 'ERROR', 'Error'
    CANCELED = 'CANCELED', 'Canceled'


class TiledJobStatus(models.TextChoices):
    QUEUED = 'QUEUED', 'Queued'
    RENDERING = 'RENDERING', 'Rendering'
    ASSEMBLING = 'ASSEMBLING', 'Assembling'
    DONE = 'DONE', 'Done'
    ERROR = 'ERROR', 'Error'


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


class Job(models.Model):
    """
    Represents a single, discrete render job.
    """
    name = models.CharField(
        max_length=JOB_NAME_COLUMN_LENGTH,
        help_text="A unique name for the render job within its asset.",
        validators=[MinLengthValidator(4)]
    )
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='jobs')
    output_file_pattern = models.CharField(max_length=1024, help_text="Output file path pattern (e.g., //render/#.png)")
    renderer = models.CharField(
        max_length=16, choices=Renderer.choices, default=Renderer.BLENDER,
        help_text="Derived from the asset's project at creation; read-only.",
    )
    engine_build = models.CharField(
        max_length=32, blank=True, default='',
        help_text="Unreal jobs: the effective engine build, pinned at submission. Create-only.",
    )
    unreal_kind = models.CharField(
        max_length=8, choices=UnrealKind.choices, default=UnrealKind.RENDER,
        help_text="Unreal jobs: 'pilot', 'shots' or 'audio' for a manager-created job; read-only.",
    )
    unreal_target_sha256 = models.CharField(
        max_length=64, blank=True, default='', editable=False,
        help_text="Unreal jobs: hash of (engine build, map, sequence, preset); '' for Blender.",
    )
    start_frame = models.IntegerField(default=1)
    end_frame = models.IntegerField(default=1)
    status = models.CharField(max_length=50, choices=JobStatus.choices, default=JobStatus.QUEUED)
    assigned_worker = models.ForeignKey(Worker, on_delete=models.SET_NULL, null=True, blank=True, related_name='jobs')
    claim_generation = models.PositiveIntegerField(
        default=0, db_default=0, editable=False,
        help_text="How many times the job has been claimed; a worker's writes must name the current claim.",
    )
    target_worker = models.ForeignKey(
        Worker, on_delete=models.SET_NULL, null=True, blank=True, related_name='targeted_jobs',
        help_text="Unreal pilots: the only worker that may claim this memory test.",
    )
    unreal_memory_report = models.JSONField(
        null=True, blank=True, help_text="Unreal render and audio jobs: the accepted memory report.",
    )
    submitted_at = models.DateTimeField(default=timezone.now)
    queued_at = models.DateTimeField(
        default=timezone.now,
        help_text="Poll order within a priority: when the job was made, or last re-queued after a failure (RT-11).",
    )
    priority = models.PositiveSmallIntegerField(
        choices=JobPriority.choices, default=JobPriority.NORMAL, db_default=JobPriority.NORMAL,
        help_text="Poll order, highest first; changed through the priority action.",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    blender_version = models.ForeignKey(
        'workers.SupportedBlenderVersion',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='jobs',
        help_text="Optional version override; inherits from project when null.",
    )
    render_engine = models.CharField(max_length=50, choices=RenderEngine.choices, default=RenderEngine.CYCLES)
    render_device = models.CharField(
        max_length=10, choices=RenderDevice.choices, default=RenderDevice.ANY,
        db_index=True,
    )
    cycles_feature_set = models.CharField(
        max_length=50, choices=CyclesFeatureSet.choices, default=CyclesFeatureSet.SCENE,
    )
    render_settings = models.JSONField(
        default=dict, blank=True,
        help_text="Blender render settings overrides, e.g., {'cycles.samples': 128, 'resolution_x': 1920}",
    )
    last_output = models.TextField(blank=True, default='')
    error_message = models.TextField(blank=True, default='')
    # Linked in animation.py via FK targets; using string models to avoid circular imports
    animation = models.ForeignKey(
        'workers.Animation', on_delete=models.CASCADE, null=True, blank=True, related_name='jobs',
    )
    tiled_job = models.ForeignKey(TiledJob, on_delete=models.CASCADE, null=True, blank=True, related_name='jobs')
    animation_frame = models.ForeignKey(
        'workers.AnimationFrame', on_delete=models.CASCADE, null=True, blank=True, related_name='tile_jobs',
    )
    sequence_submission = models.ForeignKey(
        'workers.SequenceSubmission', on_delete=models.CASCADE, null=True, blank=True, related_name='jobs',
        help_text="Unreal sequence pieces and audio jobs: their submission.",
    )
    unreal_lead_in_frames = models.PositiveIntegerField(
        default=0, db_default=0, help_text="Unreal pieces: discarded frames rendered before start_frame.",
    )
    render_time_seconds = models.IntegerField(
        null=True, blank=True, help_text="The total time in seconds this job took to render.",
    )
    is_paused = models.BooleanField(
        default=False,
        help_text="If true, this job is skipped during worker polling.",
    )
    auto_requeue_count = models.IntegerField(
        default=0,
        help_text="Number of times this job has been auto-requeued by stuck job detection.",
    )
    yield_requeue_count = models.IntegerField(
        default=0,
        help_text=(
            "Number of times this job has been yield-requeued "
            "(artist return). Separate from auto_requeue_count "
            "(stuck job detection)."
        ),
    )
    output_file = models.FileField(
        upload_to=job_output_upload_path, null=True, blank=True,
        help_text="The final rendered output file uploaded by the worker.", max_length=512,
    )
    thumbnail = models.ImageField(
        upload_to=thumbnail_upload_path, null=True, blank=True,
        help_text="A preview thumbnail of the final render.", max_length=512,
    )

    @property
    def effective_blender_version(self):
        """Return explicit override or inherit from project."""
        return self.blender_version or self.asset.project.blender_version

    def save(self, *args, **kwargs):
        """Derive ``renderer`` (and an empty ``engine_build``) from the project.

        Defense in depth for ORM and Django admin creates (spec FR-MR-3):
        the API derives the same values in the serializer.  Without
        ``asset_id`` the save proceeds and the database raises
        ``IntegrityError``, as before.  ``bulk_create`` bypasses this; the
        tile and frame children it creates keep the ``BLENDER`` default.
        """
        if self._state.adding and self.asset_id:
            project = self.asset.project
            self.renderer = project.renderer
            if not self.engine_build:
                self.engine_build = project.engine_build
        update_fields = kwargs.get('update_fields')
        if self._state.adding or update_fields is None:
            self.unreal_target_sha256 = self.compute_target_sha256()
        elif {'render_settings', 'engine_build'} & set(update_fields):
            self.unreal_target_sha256 = self.compute_target_sha256()
            # A new list: the caller's sequence is left untouched.
            kwargs['update_fields'] = sorted(set(update_fields) | {'unreal_target_sha256'})
        super().save(*args, **kwargs)

    def compute_target_sha256(self):
        """The measurement target hash of an Unreal job, ``''`` otherwise (FR-PM-1).

        The output resolution and the chosen shot set stored in
        ``render_settings`` are part of the key, so every save keeps it; so
        are the draft values.
        """
        if self.renderer != Renderer.UNREAL:
            return ''
        settings = self.render_settings if isinstance(self.render_settings, dict) else {}
        return target_sha256(
            self.engine_build, settings.get('unreal.map'),
            settings.get('unreal.sequence'), settings.get('unreal.preset'),
            settings.get(RESOLUTION_KEY), settings.get(SHOT_SET_KEY), settings.get(DRAFT_KEY),
        )

    def __str__(self):
        return f"{self.name} ({self.status})"

    class Meta:
        ordering = ['-submitted_at']
        verbose_name = "Render Job"
        verbose_name_plural = "Render Jobs"
        indexes = [
            models.Index(fields=['status', 'is_paused', '-priority', 'queued_at', 'id'], name='job_poll_order_idx'),
            # Not created on MySQL (no partial indexes; Django warns W037).
            models.Index(
                fields=['renderer', 'engine_build'],
                condition=models.Q(status='QUEUED'),
                name='job_queued_renderer_build_idx',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['asset', 'name'],
                name='unique_job_name_per_asset'
            ),
            JOB_RENDERER_BUILD_CONSISTENT,
            JOB_KIND_CONSISTENT,
        ]
