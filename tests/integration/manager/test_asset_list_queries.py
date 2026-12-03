# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The asset list's query count does not grow with the number of assets
(#430: the nested ``project_details`` and its Blender version were two
queries per row).
"""
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from .scene_helpers import scene_asset

pytestmark = pytest.mark.django_db


def _list_queries(client):
    with CaptureQueriesContext(connection) as captured:
        resp = client.get('/api/assets/')
    assert resp.status_code == 200, resp.data
    return len(resp.data), len(captured)


def test_asset_list_query_count_is_flat_from_1_to_20_assets(admin_client, project, scene_roots):
    """#430: 1 asset and 20 assets take the same number of queries."""
    assert project.blender_version_id is not None
    scene_asset(project, name='Asset00')
    rows, one = _list_queries(admin_client)
    for number in range(1, 20):
        scene_asset(project, name=f'Asset{number:02d}')
    rows20, twenty = _list_queries(admin_client)
    assert (rows, rows20) == (1, 20)
    assert twenty == one
