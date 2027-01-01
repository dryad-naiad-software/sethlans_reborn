# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializers for the Asset model: scene uploads (Blender scenes SC-UP,
SC-AS) and the slim asset of a job's payload (SC-UP-9).
"""

from django.db import DatabaseError, IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import NotFound

from ..constants import AssetSourceType
from ..constants_scene import (
    BLEND_PATH_LENGTH, BLEND_PATH_ON_UPDATE, MAX_SCENE_FILE_SIZE, NOT_A_CANDIDATE, NOT_REPLACEABLE, SceneKind,
)
from ..models import Asset, Project
from ..ownership import OwnedRelatedField
from ..services import scene_limit
from ..services.row_locks import lock_own_rows
from ..services.scene_info import upload as scene_upload
from .asset_scene_insert import insert_scene_asset
from .name_checks import check_name_free, raise_if_name_taken
from .projects import ProjectSerializer
from .renderer_checks import check_immutable_and_consistent, resolve_source_strategy

# The old name of the 10 GiB scene cap; ``body_limits`` and its tests read it.
MAX_BLEND_FILE_SIZE = MAX_SCENE_FILE_SIZE

# The path rules check leading/trailing spaces themselves (FR-MU-6/7/15),
# so DRF must hand them the raw value.
_UNTRIMMED = {'trim_whitespace': False}

OTHER_OWNER = "Cannot move an asset to a project of another owner."

# SC-AS-2: every scene column is read-only; ``blend_path`` is written only on create.
SCENE_READ_FIELDS = (
    'file_name', 'scene_kind', 'scene_sha256', 'scene_size', 'blend_candidates',
    'scene_status', 'scene_info', 'scene_error',
)


class AssetSerializer(serializers.ModelSerializer):
    """
    Serializer for the `Asset` model, handling scene uploads.

    ``blend_file`` is write-only and accepted only on create (SC-UP-3);
    the stored file has no URL. ``blend_path`` picks the ``.blend`` inside
    a zip on create (SC-UP-5).
    """
    project = OwnedRelatedField(queryset=Project.objects.all())
    project_details = ProjectSerializer(source='project', read_only=True)
    blend_path = serializers.CharField(
        required=False, allow_blank=True, max_length=BLEND_PATH_LENGTH, trim_whitespace=False,
        help_text="A zip scene: the .blend inside it (create only; else choose it with choose-blend/).",
    )

    class Meta:
        model = Asset
        fields = [
            'id', 'name', 'source_type', 'blend_file', 'blend_path', *SCENE_READ_FIELDS,
            'archive_path', 'uproject_path', 'archive_sha256',
            'overlay_path', 'overlay_sha256',
            'created_at', 'project', 'project_details',
        ]
        read_only_fields = ['created_at', 'project_details', *SCENE_READ_FIELDS]
        extra_kwargs = {
            'project': {'write_only': True},
            'blend_file': {'write_only': True},
            'archive_path': _UNTRIMMED,
            'overlay_path': _UNTRIMMED,
            'uproject_path': _UNTRIMMED,
        }
        validators = []  # the name rule is checked in ``validate`` (UR-OW-5)

    def _effective_source_type(self):
        """``instance.source_type`` on update, else the request's value."""
        if isinstance(self.instance, Asset):
            return self.instance.source_type
        initial = getattr(self, 'initial_data', None)
        if hasattr(initial, 'get'):
            return initial.get('source_type', AssetSourceType.BLEND_FILE)
        return AssetSourceType.BLEND_FILE

    def get_fields(self):
        """Require ``blend_file`` exactly for new ``blend_file`` assets (FR-MR-10).

        ``Asset.blend_file`` is ``blank=True`` (shared-project assets have
        none), which would make DRF build it ``required=False``.  Restoring
        ``required`` here lets DRF's own field code produce the errors for
        a missing key and ``blend_file=''``.  An update never takes a file
        (SC-UP-3).  Schema generation has no ``initial_data`` and shows it
        required.
        """
        fields = super().get_fields()
        fields['blend_file'].required = (
            self.instance is None
            and self._effective_source_type() == AssetSourceType.BLEND_FILE
        )
        return fields

    def validate_blend_file(self, value):
        """SC-UP-1: ``.blend`` or ``.zip`` by extension and first bytes, at most 10 GiB."""
        if self.instance is not None:
            raise serializers.ValidationError(NOT_REPLACEABLE)
        value.scene_kind = scene_upload.scene_kind(value, MAX_BLEND_FILE_SIZE)
        return value

    def validate(self, attrs):
        """Generic immutability checks, the source type's strategy, then the zip rules (SC-UP-4)."""
        if self.instance is not None and 'blend_path' in attrs:
            raise serializers.ValidationError({'blend_path': [BLEND_PATH_ON_UPDATE]})
        check_immutable_and_consistent(self.instance, attrs)
        self._check_name_and_owner(attrs)
        source_type = (
            self.instance.source_type if self.instance is not None
            else attrs.get('source_type', AssetSourceType.BLEND_FILE)
        )
        strategy = resolve_source_strategy(source_type)
        attrs = strategy.validate_asset(attrs, self.instance)
        uploaded = attrs.get('blend_file')
        blend_path = attrs.pop('blend_path', '')
        if self.instance is None and uploaded:
            scene_limit.check_size(self.context['request'].user, uploaded.size)  # UR-DO-6, before the read
            attrs['_scene'] = self._scene_choice(uploaded, blend_path)
        elif blend_path:
            raise serializers.ValidationError({'blend_path': [NOT_A_CANDIDATE]})
        return attrs

    def _check_name_and_owner(self, attrs):
        """An asset name is unique per project, and an asset stays with its project's owner (UR-OW-5).

        The taken-name 400 keeps the old farm-wide rule's text, under ``name``.
        """
        project = attrs.get('project') or getattr(self.instance, 'project', None)
        if self.instance is not None and project is not None and project.owner_id != self.instance.project.owner_id:
            raise serializers.ValidationError({'project': [OTHER_OWNER]})
        name = attrs.get('name', getattr(self.instance, 'name', None))
        if project is not None and name is not None and ('name' in attrs or 'project' in attrs):
            check_name_free(Asset, Asset.objects.filter(project=project, name=name), self.instance)

    @staticmethod
    def _scene_choice(uploaded, blend_path):
        """``(candidates, chosen .blend)`` of a new scene file (SC-UP-4, SC-UP-5)."""
        if uploaded.scene_kind != SceneKind.ZIP:
            if blend_path:
                raise serializers.ValidationError({'blend_path': [NOT_A_CANDIDATE]})
            return (), ''
        with scene_upload.local_path(uploaded) as path:
            candidates = scene_upload.zip_candidates(path)
        return candidates, scene_upload.chosen_blend(candidates, blend_path)

    def create(self, validated_data):
        """Read the scene first, insert the row once with every column, then the hook (SC-AS-3, FR-PM-10)."""
        scene = validated_data.pop('_scene', None)
        uploaded = validated_data.get('blend_file')
        if scene is not None and uploaded:
            candidates, blend_path = scene
            with scene_upload.local_path(uploaded) as path:
                validated_data.update(scene_upload.scene_columns(
                    uploaded, uploaded.scene_kind, path, candidates, blend_path, validated_data['project']))
        source_type = validated_data.get('source_type', AssetSourceType.BLEND_FILE)
        strategy = resolve_source_strategy(source_type)
        if uploaded:  # a scene file: stored first, then one short transaction (UR-DO-6)
            return insert_scene_asset(self.context['request'].user, validated_data, strategy)
        with strategy.locked_write(validated_data['project']):
            asset = self._insert(validated_data)
            strategy.after_asset_create(asset)
        return asset

    def update(self, instance, validated_data):
        """Write only the sent fields: the rest of the row may have changed since it was read,
        such as a hold set meanwhile (#785).

        A move locks the old and the new Project row first. A rename or move that loses a race on the name
        is the taken-name 400 (UR-OW-5); an asset deleted meanwhile is 404.
        """
        if 'project' not in validated_data:
            return self._save_sent(instance, validated_data)
        with transaction.atomic():
            self._lock_projects(instance.project_id, validated_data['project'].pk)
            return self._save_sent(instance, validated_data)

    @staticmethod
    def _lock_projects(old_pk, new_pk):
        """Lock both Project rows in pk order, then check the move again: the new one is there, the owner the same."""
        rows = lock_own_rows(Project.objects.filter(pk__in={old_pk, new_pk}).order_by('pk'))
        owners = {project.pk: project.owner_id for project in rows}
        if new_pk not in owners:
            raise serializers.ValidationError({'project': [scene_limit.PROJECT_GONE]})
        if len(set(owners.values())) > 1:
            raise serializers.ValidationError({'project': [OTHER_OWNER]})

    def _save_sent(self, instance, validated_data):
        """Set and save the sent fields only; nothing is written when none was sent."""
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if not validated_data:
            return instance
        try:
            if transaction.get_connection().in_atomic_block:  # a savepoint keeps the caller's transaction usable
                with transaction.atomic():
                    instance.save(update_fields=sorted(validated_data))
            else:
                instance.save(update_fields=sorted(validated_data))
        except IntegrityError as exc:
            raise_if_name_taken(exc, Asset, Asset.objects.filter(
                project=validated_data.get('project', instance.project),
                name=validated_data.get('name', instance.name)).exclude(pk=instance.pk))
        except DatabaseError:  # ``update_fields`` found no row
            if Asset.objects.filter(pk=instance.pk).exists():
                raise
            raise NotFound() from None
        return instance

    def _insert(self, validated_data):
        """The row insert of an asset with no scene file (a shared project); a lost race on the name is 400 (UR-OW-5).

        A scene file goes through ``insert_scene_asset`` (UR-DO-6). The save runs in a savepoint, so a
        failed insert leaves the caller's transaction usable.
        """
        asset = Asset(**validated_data)
        try:
            with transaction.atomic():
                asset.save(force_insert=True)
        except IntegrityError as exc:
            raise_if_name_taken(exc, Asset, Asset.objects.filter(
                project=validated_data['project'], name=validated_data['name']))
            raise
        return asset


class JobAssetSerializer(serializers.ModelSerializer):
    """The asset of a job's payload (SC-UP-9): no scene_info, no candidates, no file URL.

    A Blender (``blend_file``) asset gives exactly :data:`SCENE_FIELDS`; the
    worker builds the download URL from the id. A shared-project (Unreal)
    asset also gives the delivery fields its worker reads
    (:data:`UNREAL_FIELDS`), which a Blender asset leaves out.

    The delivery fields are declared ``required=False`` and not read-only,
    so the OpenAPI schema lists them as optional (spectacular marks every
    read-only field required; review D-M2). This serializer is only ever
    nested ``read_only=True`` and never takes input.
    """
    project_details = ProjectSerializer(source='project', required=False)

    SCENE_FIELDS = ('id', 'name', 'scene_kind', 'scene_sha256', 'scene_size', 'blend_path')
    UNREAL_FIELDS = (
        'source_type', 'archive_path', 'uproject_path', 'archive_sha256',
        'overlay_path', 'overlay_sha256', 'project_details',
    )

    class Meta:
        model = Asset
        fields = [
            'id', 'name', 'scene_kind', 'scene_sha256', 'scene_size', 'blend_path',
            'source_type', 'archive_path', 'uproject_path', 'archive_sha256',
            'overlay_path', 'overlay_sha256', 'project_details',
        ]
        read_only_fields = ['id', 'name', 'scene_kind', 'scene_sha256', 'scene_size', 'blend_path']
        extra_kwargs = {name: {'required': False} for name in (
            'source_type', 'archive_path', 'uproject_path', 'archive_sha256', 'overlay_path', 'overlay_sha256',
        )}

    def to_representation(self, instance):
        if instance.source_type == AssetSourceType.SHARED_PROJECT:
            return super().to_representation(instance)
        # Plain columns only: no project query for a Blender job's poll.
        return {key: getattr(instance, key) for key in self.SCENE_FIELDS}
