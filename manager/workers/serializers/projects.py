# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializer for the Project model.
"""

from django.db import IntegrityError, transaction
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from ..constants import Renderer
from ..constants_sequence import LEAD_IN_MS_MAX, PIECE_SECONDS_MAX, PIECE_SECONDS_MIN
from ..models import Project, SupportedBlenderVersion
from ..renderers.unreal_validation import validate_sound_offsets
from .blender_versions import SupportedBlenderVersionSerializer
from .name_checks import check_name_free, raise_if_name_taken
from .renderer_checks import check_immutable_and_consistent, resolve_strategy


@extend_schema_field({'type': 'object', 'additionalProperties': {'type': 'string'}})
class CvarOverridesField(serializers.JSONField):
    """``unreal_cvar_overrides``: a CVar-name to value map (OpenAPI type)."""


@extend_schema_field({'type': 'object', 'nullable': True, 'additionalProperties': {'type': 'integer'}})
class SoundOffsetsField(serializers.JSONField):
    """``unreal_sound_offsets``: checked by ``validate_sound_offsets``."""

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            return validate_sound_offsets(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc


class ProjectSerializer(serializers.ModelSerializer):
    """
    Serializer for the `Project` model.

    ``blender_version`` accepts a SupportedBlenderVersion PK on write
    and returns a nested object on read. When omitted on create, the
    default version is used (Blender projects).  ``renderer`` is chosen
    on create and cannot change afterwards; validation and create-time
    defaults are delegated to the renderer strategy.
    """
    blender_version = serializers.PrimaryKeyRelatedField(
        queryset=SupportedBlenderVersion.objects.all(),
        required=False,
        help_text="PK of a SupportedBlenderVersion. Defaults to the default version.",
    )
    # ``allow_null`` only marks the schema nullable (Unreal projects have
    # no Blender version); the runtime output is unchanged.
    blender_version_details = SupportedBlenderVersionSerializer(
        source='blender_version', read_only=True, allow_null=True,
    )
    unreal_cvar_overrides = CvarOverridesField(
        required=False,
        help_text=(
            "Unreal projects: console variable overrides (name -> value). "
            "Not pinned per job: edits also affect jobs that are still queued."
        ),
    )

    unreal_piece_seconds = serializers.IntegerField(
        required=False, min_value=PIECE_SECONDS_MIN, max_value=PIECE_SECONDS_MAX,
        help_text="Unreal sequences: seconds of footage per piece (5-600, default 30).",
    )
    unreal_lead_in_ms = serializers.IntegerField(
        required=False, min_value=0, max_value=LEAD_IN_MS_MAX,
        help_text="Unreal sequences: lead-in rendered and thrown away before a piece (0-10000 ms, default 1000; "
                  "0 means the least, one frame).",
    )
    unreal_sound = serializers.BooleanField(
        required=False, help_text="Unreal sequences: sound on by default; each submission sets it.",
    )
    unreal_sound_offsets = SoundOffsetsField(
        required=False, allow_null=True,
        help_text=(
            'Unreal sequences: manual sound offsets {"<preset object path>@<num>/<den>": ms} (at most 64, '
            "-10000 to 10000), used only when a run's offset cannot be measured; null for none. Positive moves the "
            "sound later, negative earlier. Do not include the 7 frames of sound that Unreal drops at the start of a "
            "Movie Render Graph run with lead-in: they are corrected separately and this offset is added."
        ),
    )

    class Meta:
        model = Project
        fields = [
            'id', 'name', 'renderer', 'blender_version', 'blender_version_details',
            'engine_build', 'unreal_cvar_overrides', 'unreal_piece_seconds', 'unreal_lead_in_ms',
            'unreal_sound', 'unreal_sound_offsets', 'is_paused', 'created_at',
        ]
        read_only_fields = ['id', 'is_paused', 'created_at']
        validators = []  # the name rule is checked by ``validate_name`` (UR-OW-5)

    def _owner_id(self):
        """The owner the name is checked against: the project's own, or the caller on create."""
        if self.instance is not None:
            return self.instance.owner_id
        user = getattr(self.context.get('request'), 'user', None)
        return user.pk if user is not None and user.is_authenticated else None

    def validate_name(self, value):
        """A project name is unique per owner (UR-OW-5); the same 400 text as the old farm-wide rule."""
        check_name_free(Project, Project.objects.filter(owner_id=self._owner_id(), name=value), self.instance,
                        field_level=True)
        return value

    def validate(self, attrs):
        """Generic immutability checks, then the renderer strategy (FR-MR-11)."""
        check_immutable_and_consistent(self.instance, attrs)
        renderer = (
            self.instance.renderer if self.instance is not None
            else attrs.get('renderer', Renderer.BLENDER)
        )
        return resolve_strategy(renderer).validate_project(attrs, self.instance)

    def create(self, validated_data):
        strategy = resolve_strategy(validated_data.get('renderer', Renderer.BLENDER))
        validated_data = strategy.prepare_project_create(validated_data)
        try:
            with transaction.atomic():  # a savepoint: a lost race on the name leaves the caller's transaction usable
                return super().create(validated_data)
        except IntegrityError as exc:
            owner = validated_data.get('owner')
            raise_if_name_taken(exc, Project, Project.objects.filter(
                owner=owner, name=validated_data.get('name')))

    def update(self, instance, validated_data):
        """Lock first, write only the sent fields, then the hook (FR-PM-10).

        ``Project.save`` adds ``unreal_overrides_sha256`` when the overrides
        are written.
        """
        strategy = resolve_strategy(instance.renderer)
        with strategy.locked_write(instance) as locked:
            target = locked or instance
            for field, value in validated_data.items():
                setattr(target, field, value)
            if validated_data:
                try:
                    if transaction.get_connection().in_atomic_block:  # a savepoint keeps the caller's transaction usable
                        with transaction.atomic():
                            target.save(update_fields=sorted(validated_data))
                    else:  # autocommit (Blender): no transaction is opened (FR-PM-8)
                        target.save(update_fields=sorted(validated_data))
                except IntegrityError as exc:
                    raise_if_name_taken(exc, Project, Project.objects.filter(
                        owner_id=target.owner_id, name=target.name).exclude(pk=target.pk))
            strategy.after_project_update(target, set(validated_data))
        return target
