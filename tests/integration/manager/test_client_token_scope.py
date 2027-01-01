# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a Blender client token may do (Blender add-on BA-MGR-5, -6;
integration test 3).

A real token of the admin, sent as ``Authorization: Bearer``, through the
real viewsets: the five allowed actions answer 2xx, every other action of
the four scoped viewsets is 403 from the gate, other views treat the
header as anonymous, and a create that leaves Blender is refused (kind
selector 403, unknown keys or validation 400, the job checker 403),
never a 500.
"""
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from sethlans_manager import shutdown_request
from workers.client_token_auth import ClientTokenAuthentication
from workers.models import Animation, Asset, ClientToken, Job, Project
from workers.permissions import IsWorker

from .client_token_helpers import (
    ANIMATIONS_URL, ASSETS_URL, DENIED, JOBS_URL, PAIRING_URL, PROJECTS_URL, bearer, paired_token,
)
from .cycles_feature_set_helpers import job_payload
from .scene_helpers import STUB_BLEND, scene_asset
from .unreal_helpers import RENDER_SETTINGS, unreal_asset

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fresh_client_limiters')]


@pytest.fixture
def world(admin_user, admin_client, project, scene_roots):
    """A Blender project, asset and job, an Unreal asset, and the admin's Bearer client."""
    token, _ = paired_token(admin_user)
    asset = scene_asset(project)
    made = admin_client.post(JOBS_URL, job_payload(asset), format='json')
    assert made.status_code == 201, made.data
    return SimpleNamespace(
        client=bearer(token), token=token, project=project, asset=asset,
        job=Job.objects.get(pk=made.data['id']), unreal=unreal_asset(),
    )


def _upload(w, **extra):
    body = {'project': str(w.project.pk), 'name': 'FromBlender',
            'blend_file': SimpleUploadedFile('scene.blend', STUB_BLEND), **extra}
    return w.client.post(ASSETS_URL, body, format='multipart')


def _animation(project, asset):
    return {'name': 'Anim', 'project': str(project.pk), 'asset_id': asset.pk,
            'output_file_pattern': 'anim_####.png', 'start_frame': 1, 'end_frame': 2, 'frame_step': 1}


def _unreal_job(asset):
    return {'name': 'UnrealStill', 'asset_id': asset.pk, 'output_file_pattern': '//render/still.png',
            'start_frame': 1000, 'end_frame': 1000, 'render_settings': dict(RENDER_SETTINGS)}


ALLOWED = {
    'project list': lambda w: w.client.get(PROJECTS_URL),
    'project create': lambda w: w.client.post(
        PROJECTS_URL, {'name': 'FromBlender', 'blender_version': w.project.blender_version_id}, format='json'),
    'asset create': _upload,
    'asset upload check': lambda w: w.client.get(f'{ASSETS_URL}upload-check/', {'size': 1}),
    'job create': lambda w: w.client.post(JOBS_URL, job_payload(w.asset, name='FromBlender'), format='json'),
    'animation create': lambda w: w.client.post(ANIMATIONS_URL, _animation(w.project, w.asset), format='json'),
}


@pytest.mark.parametrize('call', list(ALLOWED.values()), ids=list(ALLOWED))
def test_the_allowed_actions_answer_2xx(world, call):
    """BA-MGR-6: ``CLIENT_KIND_ACTIONS['blender']`` are the actions a Blender token may call."""
    resp = call(world)
    assert 200 <= resp.status_code < 300, resp.data


GATED = {
    'project delete': lambda w: w.client.delete(f'{PROJECTS_URL}{w.project.pk}/'),
    'cancel_all_jobs': lambda w: w.client.post(f'{PROJECTS_URL}{w.project.pk}/cancel_all_jobs/'),
    'job claim (its own worker permission)': lambda w: w.client.post(
        f'{JOBS_URL}{w.job.pk}/claim/', {'worker_id': 1}, format='json'),
    'asset delete': lambda w: w.client.delete(f'{ASSETS_URL}{w.asset.pk}/'),
}


@pytest.mark.parametrize('call', list(GATED.values()), ids=list(GATED))
def test_other_actions_of_the_scoped_viewsets_are_403(world, call):
    """BA-MGR-6: the gate refuses before the view's own permissions; nothing changes."""
    resp = call(world)
    assert (resp.status_code, resp.data) == (403, {'detail': DENIED})
    assert Project.objects.filter(pk=world.project.pk).exists()
    assert Asset.objects.filter(pk=world.asset.pk).exists()
    assert Job.objects.get(pk=world.job.pk).status == world.job.status


OUTSIDE = {
    'heartbeat list': lambda w: w.client.get('/api/heartbeat/'),
    'regenerate enrollment key': lambda w: w.client.post('/api/auth/regenerate_enrollment_key/'),
    'system shutdown': lambda w: w.client.post('/api/system/shutdown/'),
    'make a pairing code': lambda w: w.client.post(PAIRING_URL, format='json'),
    'add-on download': lambda w: w.client.get('/api/blender-addon/'),
}


@pytest.mark.parametrize('call', list(OUTSIDE.values()), ids=list(OUTSIDE))
def test_other_views_treat_the_token_as_anonymous(world, mocker, call):
    """BA-MGR-5, -6: ``ClientTokenAuthentication`` is only on the scoped views; elsewhere 401 or 403."""
    ask = mocker.patch.object(shutdown_request, 'ask')  # a wrong answer must not stop the test run (#887)
    resp = call(world)
    assert resp.status_code in (401, 403), resp.data
    ask.assert_not_called()


def test_a_client_token_is_never_a_worker(world):
    """BA-MGR-6: the request authenticates as the token's user, and ``IsWorker`` is false."""
    raw = APIRequestFactory().get(JOBS_URL, HTTP_AUTHORIZATION=f'Bearer {world.token}')
    request = Request(raw, authenticators=[ClientTokenAuthentication()])
    assert isinstance(request.auth, ClientToken)
    assert IsWorker().has_permission(request, None) is False
    assert not hasattr(request.user, 'worker_profile')


REFUSED = {
    'job with "status"': (lambda w: w.client.post(
        JOBS_URL, job_payload(w.asset, name='Done', status='DONE'), format='json'), 400),
    'Unreal project': (lambda w: w.client.post(
        PROJECTS_URL, {'name': 'U', 'renderer': 'UNREAL'}, format='json'), 403),
    'shared_project asset': (lambda w: _upload(w, source_type='shared_project'), 403),
    'job on Unreal asset, valid Unreal body': (lambda w: w.client.post(
        JOBS_URL, _unreal_job(w.unreal), format='json'), 403),
    'job on Unreal asset, Blender body': (lambda w: w.client.post(
        JOBS_URL, job_payload(w.unreal), format='json'), 400),
    'animation on Unreal project': (lambda w: w.client.post(
        ANIMATIONS_URL, _animation(w.unreal.project, w.unreal), format='json'), 400),
    'JSON array body': (lambda w: w.client.post(PROJECTS_URL, [{'name': 'A'}], format='json'), 400),
    'renderer as a list': (lambda w: w.client.post(
        PROJECTS_URL, {'name': 'L', 'renderer': ['UNREAL']}, format='json'), 403),
}


def _counts():
    return [model.objects.count() for model in (Project, Asset, Job, Animation)]


@pytest.mark.parametrize('call, status', list(REFUSED.values()), ids=list(REFUSED))
def test_a_create_outside_blender_is_refused(world, call, status):
    """BA-MGR-6: kind selector 403, unknown keys or validation 400, job checker 403; nothing made."""
    before = _counts()
    resp = call(world)
    assert resp.status_code == status, resp.data
    if status == 403:
        assert resp.data == {'detail': DENIED}
    assert _counts() == before


def test_the_list_hides_unreal_projects(world, admin_client):
    """BA-MGR-6: ``('project', 'list')`` is filtered to Blender projects for a Blender token only."""
    names = {p['name'] for p in world.client.get(PROJECTS_URL).data}
    assert names == {world.project.name}
    assert world.unreal.project.name in {p['name'] for p in admin_client.get(PROJECTS_URL).data}
