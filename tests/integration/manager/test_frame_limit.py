# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#645: Blender's highest frame is 1048574, and no frame range ends in a server error.
"""
import pytest
from django.db import connection

from workers.constants import RenderSettings, TilingConfiguration
from workers.constants_scene import FRAME_TOO_HIGH
from workers.models import Animation, Job, Project
from workers.parent_status import refresh_tiled_animation

from .cycles_feature_set_helpers import patch, post, version
from .scene_helpers import scene_asset

pytestmark = pytest.mark.django_db

LAST = 1_048_574
HUGE = 9_223_372_036_854_775_807  # the largest value SQLite's integer column holds
holds_huge = pytest.mark.skipif(connection.vendor != 'sqlite', reason="only SQLite's integer column holds HUGE")
TILED = {
    'tiling_config': TilingConfiguration.TILE_2X2,
    'render_settings': {RenderSettings.RESOLUTION_X: 100, RenderSettings.RESOLUTION_Y: 100},
}
KINDS = {'job': ('job', {}, 1), 'animation': ('animation', {}, 1), 'tiled animation': ('animation', TILED, 4)}


@pytest.fixture
def asset45(scene_roots):
    return scene_asset(Project.objects.create(name='Proj645', blender_version=version('4.5')))


@pytest.mark.parametrize('kind, extra, jobs', list(KINDS.values()), ids=list(KINDS))
def test_the_last_blender_frame_is_accepted(admin_client, asset45, kind, extra, jobs):
    """#645: frame 1048574 is Blender's last."""
    resp = post(admin_client, kind, asset45, start_frame=LAST, end_frame=LAST, **extra)
    assert resp.status_code == 201, resp.data
    assert Job.objects.count() == jobs


@pytest.mark.parametrize('kind, extra, jobs', list(KINDS.values()), ids=list(KINDS))
def test_a_frame_past_the_last_is_refused(admin_client, asset45, kind, extra, jobs):
    """#645: 400 with one plain sentence under each frame key that is too high; nothing is made."""
    resp = post(admin_client, kind, asset45, start_frame=LAST + 1, end_frame=LAST + 1, **extra)
    assert resp.status_code == 400, resp.data
    assert resp.data == {'start_frame': [FRAME_TOO_HIGH], 'end_frame': [FRAME_TOO_HIGH]}
    assert not (Job.objects.exists() or Animation.objects.exists())


def test_a_huge_range_is_refused(admin_client, asset45):
    """#645: 400, not a server error; the words differ by database, as a 32-bit column refuses HUGE itself."""
    resp = post(admin_client, 'animation', asset45, start_frame=0, end_frame=HUGE)
    assert resp.status_code == 400, resp.data
    assert list(resp.data) == ['end_frame']


def test_an_update_to_a_frame_past_the_last_is_refused(admin_client, asset45):
    """#645: create and update are checked alike (an animation's frames are fixed, #646)."""
    pk = post(admin_client, 'job', asset45, start_frame=1, end_frame=1).data['id']
    resp = patch(admin_client, 'job', pk, {'end_frame': LAST + 1})
    assert (resp.status_code, resp.data) == (400, {'end_frame': [FRAME_TOO_HIGH]})


def test_changing_one_frame_of_an_old_high_job_cannot_leave_a_range(admin_client, asset45):
    """#645, #551: the single-frame rule still holds when only the other stored frame is too high."""
    pk = post(admin_client, 'job', asset45).data['id']
    Job.objects.filter(pk=pk).update(start_frame=LAST + 1, end_frame=LAST + 1)
    resp = patch(admin_client, 'job', pk, {'end_frame': 5})
    assert resp.status_code == 400, resp.data
    assert list(resp.data) == ['end_frame']


@pytest.mark.parametrize('kind, model', [('job', Job), ('animation', Animation)])
def test_an_update_without_frames_passes_on_an_old_high_row(admin_client, asset45, kind, model):
    """#645: a row saved before the limit is not refused unless its frames are touched."""
    pk = post(admin_client, kind, asset45, start_frame=1, end_frame=1).data['id']
    model.objects.filter(pk=pk).update(start_frame=LAST + 1, end_frame=LAST + 1)
    resp = patch(admin_client, kind, pk, {'name': 'Renamed645'})
    assert resp.status_code == 200, resp.data


@holds_huge
def test_an_old_row_with_a_huge_range_can_still_be_listed(admin_client, asset45):
    """#645: ``total_frames`` counts without ``len(range())``, which overflows."""
    post(admin_client, 'animation', asset45)
    Animation.objects.update(start_frame=0, end_frame=HUGE)
    resp = admin_client.get('/api/animations/')
    assert resp.status_code == 200
    assert resp.data[0]['total_frames'] == HUGE + 1


@pytest.mark.parametrize('frames, errors', [
    ({'frame_step': 0}, {'frame_step': ['frame_step must be a positive integer.']}),
    ({'start_frame': 2, 'end_frame': 1}, {'end_frame': ['end_frame must be greater than or equal to start_frame.']}),
], ids=['step 0', 'end before start'])
def test_an_animation_without_frames_is_refused(admin_client, asset45, frames, errors):
    """#645, #646: only the create can set these, and with either no frame would be counted."""
    resp = post(admin_client, 'animation', asset45, **frames)
    assert (resp.status_code, resp.data) == (400, errors)


@holds_huge
def test_a_tiled_animation_with_an_old_huge_range_is_still_refreshed(admin_client, asset45):
    """#645: the status refresh after a tile counts without ``len(range())`` too."""
    pk = post(admin_client, 'animation', asset45, **TILED).data['id']
    Animation.objects.filter(pk=pk).update(start_frame=0, end_frame=HUGE)
    assert refresh_tiled_animation(pk) is False
