# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Job creation against the scene (Blender scenes SC-UP-6, SC-UP-7, SC-FM-3,
test 10): ``check_blender_scene`` in the Job, TiledJob and Animation
serializers, frames from 0, and ``cycles.feature_set`` only when the job's
value is not ``SCENE``. (The tiled-animation resolution refusal is video
output's, already tested.)
"""
import pytest

from workers.constants import RenderSettings
from workers.constants_scene import CHOOSE_FIRST, NEGATIVE_FRAME, UPLOAD_AGAIN
from workers.models import Job

from .cycles_feature_set_helpers import KINDS, post, version
from .scene_helpers import scene_asset

pytestmark = pytest.mark.django_db

ALL_KINDS = list(KINDS)


@pytest.fixture
def project45(scene_roots):
    from workers.models import Project
    return Project.objects.create(name='Proj45', blender_version=version('4.5'))


GUARDS = {
    'choose': ({'kind': 'zip', 'status': 'choose', 'candidates': ('a.blend', 'b.blend')}, CHOOSE_FIRST),
    'zip with no .blend, not read (ORM or admin, D-M1)': ({'kind': 'zip', 'status': ''}, CHOOSE_FIRST),
    'zip with no .blend, read failed (D-M1)': ({'kind': 'zip', 'status': 'failed'}, CHOOSE_FIRST),
    'no hash': ({'sha': False, 'status': ''}, UPLOAD_AGAIN),
    'needs newer Blender': ({'info': {'min_blender': '5.0', 'saved_with': '5.0'}},
                            "This scene needs Blender 5.0 or newer; the job uses 4.5."),
}


@pytest.mark.parametrize('kind', ALL_KINDS)
@pytest.mark.parametrize('columns, message', list(GUARDS.values()), ids=list(GUARDS))
def test_a_scene_that_cannot_render_refuses_the_job(admin_client, project45, kind, columns, message):
    """SC-UP-6, D-M1: 400 under ``asset_id`` for jobs, tiled jobs and animations (a zip needs its ``.blend``)."""
    asset = scene_asset(project45, **columns)
    resp = post(admin_client, kind, asset)
    assert (resp.status_code, resp.data) == (400, {'asset_id': [message]})


@pytest.mark.parametrize('kind', ALL_KINDS)
@pytest.mark.parametrize('columns', [
    {'status': 'failed', 'info': None}, {'info': {'min_blender': '4.5'}}, {'status': '', 'info': None},
], ids=['failed read', 'min_blender equal', 'not read (ORM)'])
def test_a_renderable_scene_allows_the_job(admin_client, project45, kind, columns):
    """SC-AS-2: a ``failed`` read still allows jobs; ``min_blender`` up to the job's version is fine."""
    resp = post(admin_client, kind, scene_asset(project45, **columns))
    assert resp.status_code == 201, resp.data


def test_the_job_s_own_newer_version_allows_the_scene(admin_client, project45):
    """SC-UP-6: the job's effective version (its own override) is the one compared."""
    asset = scene_asset(project45, info={'min_blender': '5.0'})
    resp = post(admin_client, 'job', asset, blender_version=version('5.0').pk)
    assert resp.status_code == 201, resp.data


@pytest.mark.parametrize('kind', ['job', 'animation'])
@pytest.mark.parametrize('frames, key', [
    ({'start_frame': -1, 'end_frame': 1}, 'start_frame'),
    ({'start_frame': 0, 'end_frame': -1}, 'end_frame'),
], ids=['start -1', 'end -1'])
def test_frames_below_0_are_refused(admin_client, project45, kind, frames, key):
    """SC-UP-7: 400 under the frame key."""
    resp = post(admin_client, kind, scene_asset(project45), **frames)
    assert resp.status_code == 400
    assert resp.data[key] == [NEGATIVE_FRAME]


@pytest.mark.parametrize('kind', ['job', 'animation'])
def test_frame_0_is_accepted(admin_client, project45, kind):
    """SC-UP-7: Blender renders frame 0."""
    resp = post(admin_client, kind, scene_asset(project45), start_frame=0, end_frame=0 if kind == 'job' else 1)
    assert resp.status_code == 201, resp.data


def test_a_worker_status_patch_is_never_refused_by_the_scene(admin_client, project45):
    """SC-UP-6: only a create, or an update of the asset or version, checks the scene."""
    asset = scene_asset(project45)
    pk = post(admin_client, 'job', asset).data['id']
    asset.__class__.objects.filter(pk=asset.pk).update(scene_status='choose')
    resp = admin_client.patch(f'/api/jobs/{pk}/', {'name': 'Renamed'}, format='json')
    assert resp.status_code == 200, resp.data


@pytest.mark.parametrize('feature_set, expected', [
    (None, None), ('SCENE', None), ('SUPPORTED', 'SUPPORTED'), ('EXPERIMENTAL', 'EXPERIMENTAL'),
], ids=['default', 'SCENE', 'SUPPORTED', 'EXPERIMENTAL'])
def test_a_single_job_sends_the_feature_set_only_when_not_scene(admin_client, project45, feature_set, expected):
    """SC-FM-3: the manager injects ``cycles.feature_set`` only when the job's value is not ``SCENE``."""
    extra = {} if feature_set is None else {'cycles_feature_set': feature_set}
    resp = post(admin_client, 'job', scene_asset(project45), **extra)
    assert resp.status_code == 201, resp.data
    settings = Job.objects.get(pk=resp.data['id']).render_settings
    assert settings.get(RenderSettings.CYCLES_FEATURE_SET) == expected


@pytest.mark.parametrize('kind', ['tiled_job', 'animation'])
def test_children_of_a_scene_default_carry_no_feature_set(admin_client, project45, kind):
    """SC-FM-3: tiled jobs and animations left at ``SCENE`` send no key to their child jobs."""
    resp = post(admin_client, kind, scene_asset(project45))
    assert resp.status_code == 201, resp.data
    children = Job.objects.filter(**{kind: resp.data['id']})
    assert children and all(RenderSettings.CYCLES_FEATURE_SET not in job.render_settings for job in children)


def test_an_animation_nests_the_slim_asset(admin_client, project45):
    """Review D-M3: the polled animation list carries the six slim asset fields, not the scene read."""
    asset = scene_asset(project45, info={'min_blender': '4.5', 'warnings': ['w']})
    assert post(admin_client, 'animation', asset).status_code == 201
    [row] = admin_client.get('/api/animations/').data
    assert set(row['asset']) == {'id', 'name', 'scene_kind', 'scene_sha256', 'scene_size', 'blend_path'}
