# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import uuid
from django.conf import settings
from django.db import models
from django.core.files.base import ContentFile
from django.core.validators import MinLengthValidator
from django.utils.text import slugify

from shared.unreal.validation import overrides_sha256

from ..constants import AssetSourceType, Renderer
from ..constants_scene import (
    BLEND_PATH_LENGTH, FILE_NAME_LENGTH, SCENE_ERROR_LENGTH, SCENE_KIND_LENGTH, SCENE_STATUS_LENGTH,
    SceneKind, SceneStatus,
)
from ..constants_sequence import LEAD_IN_MS_DEFAULT, PIECE_SECONDS_DEFAULT
from ..storage import SceneStorage
from .renderer_constraints import ASSET_SOURCE_FIELDS_CONSISTENT, PROJECT_RENDERER_FIELDS_CONSISTENT
from .scene_fill import fill_scene_fields
from .upload_paths import asset_upload_path


class Project(models.Model):
    """
    Represents a top-level creative project for organizing assets and jobs.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(
        max_length=40,
        validators=[MinLengthValidator(4)]
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='projects',
        help_text="The user the project belongs to; no owner means only admins see it (UR-OW-1).",
    )
    renderer = models.CharField(
        max_length=16, choices=Renderer.choices, default=Renderer.BLENDER,
        help_text="The render application for every job in this project. Cannot change after creation.",
    )
    blender_version = models.ForeignKey(
        'workers.SupportedBlenderVersion',
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='projects',
        help_text="The Blender version series used for all jobs in this project (Blender projects only).",
    )
    engine_build = models.CharField(
        max_length=32, blank=True, default='',
        help_text="Exact Unreal Engine build, e.g. 5.8.4-58902052 (Unreal projects only).",
    )
    unreal_cvar_overrides = models.JSONField(
        default=dict, blank=True,
        help_text=(
            "Per-project Unreal console variables (name -> value). Not pinned per job: "
            "workers read them at claim time, so edits also affect jobs that are still queued."
        ),
    )
    unreal_overrides_sha256 = models.CharField(
        max_length=64, blank=True, default='', db_default='', editable=False,
        help_text="Unreal projects: hash of unreal_cvar_overrides (measurement key); '' for Blender.",
    )
    # Unreal sequence rendering.  Each submission copies them at create,
    # so an edit never changes a running submission.  ``db_default``: the
    # migration adds the columns without rewriting the table (0028).
    unreal_piece_seconds = models.PositiveSmallIntegerField(
        default=PIECE_SECONDS_DEFAULT, db_default=PIECE_SECONDS_DEFAULT,
        help_text="Unreal sequences: seconds of footage per piece (5-600).",
    )
    unreal_lead_in_ms = models.PositiveIntegerField(
        default=LEAD_IN_MS_DEFAULT, db_default=LEAD_IN_MS_DEFAULT,
        help_text="Unreal sequences: discarded lead-in before a piece that starts mid-stretch (0-10000 ms).",
    )
    unreal_sound = models.BooleanField(
        default=True, db_default=True, help_text="Unreal sequences: sound on by default; set by each submission.",
    )
    unreal_sound_offsets = models.JSONField(
        null=True, blank=True,
        help_text=(
            'Unreal sequences: manual sound offsets in ms, {"<preset>@<num>/<den>": ms}, used only when '
            "a run's offset cannot be measured; null means none."
        ),
    )
    is_paused = models.BooleanField(
        default=False, db_default=False,
        help_text="While true none of the project's QUEUED jobs is offered to a worker (PP-1); running jobs finish.",
    )
    pause_changed_at = models.DateTimeField(
        null=True, blank=True, help_text="When the project was last paused or resumed (PP-1).",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        """Keep ``unreal_overrides_sha256`` in step with the overrides (FR-PM-1).

        A save whose ``update_fields`` names ``unreal_cvar_overrides`` also
        writes the hash.
        """
        self.unreal_overrides_sha256 = (
            overrides_sha256(self.unreal_cvar_overrides)
            if self.renderer == Renderer.UNREAL else ''
        )
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and 'unreal_cvar_overrides' in update_fields:
            kwargs['update_fields'] = sorted(set(update_fields) | {'unreal_overrides_sha256'})
        super().save(*args, **kwargs)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            PROJECT_RENDERER_FIELDS_CONSISTENT,
            models.UniqueConstraint(fields=['owner', 'name'], name='project_name_per_owner'),
        ]


class Asset(models.Model):
    """
    Represents the scene data of a project: an uploaded `.blend` or `.zip`
    scene (Blender scenes SC-UP), or (``source_type='shared_project'``) a
    project archive on the Sethlans share.

    Accepts:
      - a normal Django File/UploadedFile,
      - OR raw bytes (wrapped into a ContentFile automatically).

    The scene file lives under ``SCENE_ROOT`` (``SceneStorage``, SC-UP-3).
    The scene columns (SC-AS-1) are set by the API at upload and by
    choose-blend and read-scene; a file saved here without its hash gets
    its kind, size and SHA-256 at ``save()`` (``scene_fill``).
    """
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='assets')
    name = models.CharField(
        max_length=255,
        help_text="A name for the asset, unique within its project.",
    )
    source_type = models.CharField(
        max_length=32, choices=AssetSourceType.choices, default=AssetSourceType.BLEND_FILE,
        help_text="How the scene data reaches the workers. Cannot change after creation.",
    )
    blend_file = models.FileField(
        upload_to=asset_upload_path,
        storage=SceneStorage(),
        blank=True,
        help_text="The uploaded .blend or .zip scene (required for blend_file assets); never served by URL.",
    )
    # Blender scenes SC-AS-1: all read-only in the API (SC-AS-2).
    scene_kind = models.CharField(
        max_length=SCENE_KIND_LENGTH, choices=SceneKind.choices, blank=True, default='',
        help_text="'blend' or 'zip', from the file's extension and first bytes.",
    )
    scene_sha256 = models.CharField(
        max_length=64, blank=True, default='', help_text="Lowercase hex SHA-256 of the scene file.",
    )
    scene_size = models.PositiveBigIntegerField(null=True, blank=True, help_text="Size of the scene file in bytes.")
    file_name = models.CharField(
        max_length=FILE_NAME_LENGTH, blank=True, default='', help_text="The uploaded file's base name.",
    )
    blend_path = models.CharField(
        max_length=BLEND_PATH_LENGTH, blank=True, default='',
        help_text="A zip scene: the chosen .blend inside the zip; '' for a .blend scene.",
    )
    blend_candidates = models.JSONField(
        default=list, blank=True, help_text="A zip scene: the .blend files inside it, sorted.",
    )
    scene_status = models.CharField(
        max_length=SCENE_STATUS_LENGTH, choices=SceneStatus.choices, blank=True, default='',
        help_text="'ready', 'choose' (pick the .blend first) or 'failed' (jobs still allowed).",
    )
    scene_info = models.JSONField(null=True, blank=True, help_text="The scene's own settings, read at upload.")
    scene_error = models.CharField(
        max_length=SCENE_ERROR_LENGTH, blank=True, default='', help_text="Why the scene read failed.",
    )
    # Internal (UR-SC-4): in no serializer. Set at the upload, cleared by ``move_projects``; False is guarded.
    uploaded_by_admin = models.BooleanField(
        default=False, db_default=False, editable=False,
        help_text="Whether an admin uploaded this scene file. "
                  "False when unknown, and once its project moved to another owner.",
    )
    archive_path = models.CharField(
        max_length=512, blank=True, default='',
        help_text="Path of the project .zip relative to the Sethlans share root, '/'-separated.",
    )
    uproject_path = models.CharField(
        max_length=260, blank=True, default='',
        help_text="Relative path of the .uproject inside the archive.",
    )
    archive_sha256 = models.CharField(
        max_length=64, blank=True, default='',
        help_text="Lowercase hex SHA-256 of the archive bytes (mandatory for shared_project assets).",
    )
    overlay_path = models.CharField(
        max_length=512, blank=True, default='',
        help_text="Optional overlay directory relative to the Sethlans share root.",
    )
    overlay_sha256 = models.CharField(
        max_length=64, blank=True, default='',
        help_text="Overlay digest (mandatory whenever overlay_path is set).",
    )
    # #785, Unreal: written only by ``services/card_hold.py``, each with one UPDATE of these columns.
    card_hold_since = models.DateTimeField(
        null=True, blank=True,
        help_text="Since when no more jobs of this version are given out, because it stopped graphics cards.",
    )
    card_hold_lifted_at = models.DateTimeField(
        null=True, blank=True, help_text="When an admin last let this version go on; older card faults do not count.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['-created_at']
        constraints = [
            ASSET_SOURCE_FIELDS_CONSISTENT,
            models.UniqueConstraint(fields=['project', 'name'], name='asset_name_per_project'),
        ]

    def _ensure_blend_file_is_named_file(self):
        """
        If `blend_file` is raw bytes or a file-like without a name,
        wrap/replace it with a ContentFile carrying a sensible filename.
        """
        value = self.blend_file

        # Case 1: raw bytes / bytearray assigned directly
        if isinstance(value, (bytes, bytearray)):
            filename = f"{slugify(self.name) or 'asset'}-{uuid.uuid4().hex[:8]}.blend"
            self.blend_file = ContentFile(bytes(value), name=filename)
            return

        # No file (shared-project assets): an empty FieldFile raises
        # ValueError, not AttributeError, from ``hasattr(value, 'read')``.
        if not value:
            return
        # A stored file (an update): ``hasattr(value, 'read')`` would open it and leave it open.
        if getattr(value, '_committed', False):
            return

        # Case 2: a file-like object with no `.name`
        # Guard against Django's FieldFile (which already has a name attribute)
        if hasattr(value, 'read') and not hasattr(value, 'name'):
            filename = f"{slugify(self.name) or 'asset'}-{uuid.uuid4().hex[:8]}.blend"
            data = value.read()
            self.blend_file = ContentFile(data, name=filename)
            return

        # Case 3: Already a Django FieldFile/File with a name -> nothing to do.

    def save(self, *args, **kwargs):
        self._ensure_blend_file_is_named_file()
        fill_scene_fields(self)
        super().save(*args, **kwargs)
