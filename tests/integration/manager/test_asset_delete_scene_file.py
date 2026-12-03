# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Deleting an asset removes its scene file once the delete commits (review
D-M5, Blender scenes SC-UP-10); the start sweep stays the fallback.
"""
from unittest import mock

import pytest

from workers.models import Asset
from workers.views import assets as asset_views

from .scene_helpers import files_under, scene_asset

pytestmark = pytest.mark.django_db


def test_the_scene_file_goes_when_the_delete_commits(admin_client, project, scene_roots,
                                                     django_capture_on_commit_callbacks):
    """D-M5: 204, the row is gone, and the stored file is removed on commit (not before)."""
    asset = scene_asset(project)
    stored = scene_roots[0].joinpath(*asset.blend_file.name.split('/'))
    assert stored.is_file()
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        resp = admin_client.delete(f'/api/assets/{asset.pk}/')
    assert resp.status_code == 204
    assert stored.is_file() and len(callbacks) == 1
    callbacks[0]()
    assert not Asset.objects.filter(pk=asset.pk).exists()
    assert files_under(scene_roots[0]) == []


def test_the_other_assets_scene_stays(admin_client, project, scene_roots, django_capture_on_commit_callbacks):
    """D-M5: only the deleted asset's own file is removed."""
    gone, kept = scene_asset(project, name='Gone'), scene_asset(project, name='Kept')
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'/api/assets/{gone.pk}/').status_code == 204
    assert files_under(scene_roots[0]) == [scene_roots[0].joinpath(*kept.blend_file.name.split('/'))]


@pytest.mark.parametrize('outcome', [OSError('in use'), ValueError('link'), False], ids=['OSError', 'refused', 'not gone'])
def test_a_failed_removal_is_logged_and_never_raises(outcome, monkeypatch):
    """D-M5: a file in use on Windows (or a refused path) is logged and left to the start sweep."""
    def remove(_name):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    monkeypatch.setattr(asset_views.media_remove, 'remove_scene_file', remove)
    with mock.patch.object(asset_views, 'logger') as logger:
        asset_views.remove_deleted_scene('0a1b2c3d-0000-4000-8000-000000000000/abcd1234.blend')
    logger.warning.assert_called_once()
