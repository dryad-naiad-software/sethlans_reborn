# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A single job's ``cycles.feature_set`` key follows its fields as the
tiled-job and animation views do (Blender review m1, SC-FM-3, #244): a raw
key is removed on Blender 5.0+, and an update never leaves a stale key.
"""
import pytest

from workers.constants import RenderSettings
from workers.models import Job

from .cycles_feature_set_helpers import blend_asset, created_pk, patch, post, version

pytestmark = pytest.mark.django_db

KEY = RenderSettings.CYCLES_FEATURE_SET


def _key(pk):
    return Job.objects.get(pk=pk).render_settings.get(KEY)


@pytest.mark.parametrize('series, expected', [('5.0', None), ('4.5', 'EXPERIMENTAL')], ids=['5.0', '4.5'])
def test_a_raw_key_is_removed_on_5x_only(admin_client, scene_roots, series, expected):
    """m1: a client's raw ``cycles.feature_set`` never reaches a 5.0+ job (as the parent views do)."""
    asset = blend_asset(series, f'Raw{series}')
    pk = created_pk(post(admin_client, 'job', asset, render_settings={KEY: 'EXPERIMENTAL'}))
    assert _key(pk) == expected


@pytest.mark.parametrize('change, expected', [
    ({'cycles_feature_set': 'SCENE'}, None),
    ({'cycles_feature_set': 'EXPERIMENTAL'}, 'EXPERIMENTAL'),
    ({'render_engine': 'BLENDER_EEVEE_NEXT'}, None),
    ({'render_settings': {'cycles.samples': 8}}, 'SUPPORTED'),
    ({'name': 'Renamed'}, 'SUPPORTED'),
], ids=['to SCENE', 'to EXPERIMENTAL', 'to EEVEE', 'settings replaced', 'unrelated field'])
def test_an_update_re_derives_the_key(admin_client, scene_roots, change, expected):
    """m1: PATCH of the feature set, engine or settings re-derives the key; other PATCHes leave it."""
    asset = blend_asset('4.5', 'Patch45')
    pk = created_pk(post(admin_client, 'job', asset, cycles_feature_set='SUPPORTED'))
    assert _key(pk) == 'SUPPORTED'
    resp = patch(admin_client, 'job', pk, change)
    assert resp.status_code == 200, resp.data
    assert _key(pk) == expected


def test_a_move_to_5x_drops_the_key(admin_client, scene_roots):
    """m1, #244: a PATCH of ``blender_version`` to 5.0 leaves no feature-set key behind."""
    asset = blend_asset('4.5', 'Move45')
    pk = created_pk(post(admin_client, 'job', asset, cycles_feature_set='SUPPORTED'))
    resp = patch(admin_client, 'job', pk, {'blender_version': version('5.0').pk})
    assert resp.status_code == 200, resp.data
    assert _key(pk) is None
