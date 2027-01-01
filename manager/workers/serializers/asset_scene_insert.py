# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The insert of a new scene asset (UR-DO-6, FR-PM-10).

The scene is read and its columns built before this runs. Here the file is moved into ``SCENE_ROOT``
(slow, so outside any lock), then one short transaction locks the user rows, reads the project again,
checks the scene limit and inserts (``services.scene_limit.locked_for_insert``). The row keeps whether an admin
uploaded it, decided under that lock (UR-SC-4). A refusal, a project that
is gone or moved, or an ``IntegrityError`` (at commit included) removes the stored file again.
"""
from django.db import IntegrityError
from rest_framework import serializers

from ..models import Asset, Project
from ..services import scene_limit
from ..services.scene_folder_delete import remove_scene_folder
from .name_checks import raise_if_name_taken


def _store_file(asset) -> None:
    """Move the upload into ``SCENE_ROOT`` now, as the field's ``pre_save`` would at the insert."""
    field_file = asset.blend_file
    if field_file and not field_file._committed:  # the same test ``FileField.pre_save`` makes
        field_file.save(field_file.name, field_file.file, save=False)


def _discard_file(asset) -> None:
    if asset.blend_file and asset.blend_file._committed:
        asset.blend_file.delete(save=False)


def _remove_folder_if_gone(project) -> None:
    """The store made the project's scene folder again after its delete (C23-3); a project that only moved keeps it."""
    if not Project.objects.filter(pk=project.pk).exists():
        remove_scene_folder(project.pk)


def insert_scene_asset(user, validated_data, strategy) -> Asset:
    """Store the file, then lock, re-check and insert in one transaction; the file is removed on any failure."""
    project = validated_data['project']
    asset = Asset(**validated_data)
    _store_file(asset)
    try:
        with scene_limit.locked_for_insert(user, project, asset.scene_size or 0) as by_admin:
            asset.uploaded_by_admin = by_admin
            with strategy.locked_write(project):
                asset.save(force_insert=True)
                strategy.after_asset_create(asset)
    except scene_limit.ProjectGone:
        _discard_file(asset)
        _remove_folder_if_gone(project)
        raise serializers.ValidationError({'project': [scene_limit.PROJECT_GONE]}) from None
    except IntegrityError as exc:
        _discard_file(asset)
        if Project.objects.filter(pk=project.pk).exists():
            # The project is there: a lost race on the name is the taken-name 400 (UR-OW-5).
            raise_if_name_taken(exc, Asset, Asset.objects.filter(project=project, name=validated_data['name']))
            raise
        _remove_folder_if_gone(project)
        raise serializers.ValidationError({'project': [scene_limit.PROJECT_GONE]}) from None
    except BaseException:
        # An ``on_commit`` callback that raises after the commit must not delete a committed asset's file.
        if not Asset.objects.filter(pk=asset.pk).exists():
            _discard_file(asset)
        raise
    return asset
