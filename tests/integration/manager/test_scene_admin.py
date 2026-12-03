# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Django admin with URL-less scene files (Blender scenes SC-UP-3,
SC-AS-2): the asset list and change page show the stored name, never a
URL (``SceneStorage.url`` raises), and the scene columns are read-only.
"""
import pytest
from django.test import Client

from workers.admin import AssetAdmin

from .scene_helpers import scene_asset

pytestmark = pytest.mark.django_db


def test_asset_list_and_change_page_render(admin_user, project, scene_roots):
    asset = scene_asset(project)
    client = Client()
    client.force_login(admin_user)
    listing = client.get('/admin/workers/asset/')
    assert listing.status_code == 200
    change = client.get(f'/admin/workers/asset/{asset.pk}/change/')
    assert change.status_code == 200
    assert asset.blend_file.name in change.content.decode()
    assert 'name="blend_file"' not in change.content.decode()  # a scene is never replaced


def test_the_scene_columns_are_read_only():
    assert {'scene_kind', 'scene_sha256', 'scene_size', 'file_name', 'blend_path', 'blend_candidates',
            'scene_status', 'scene_info', 'scene_error'} <= set(AssetAdmin.readonly_fields)
