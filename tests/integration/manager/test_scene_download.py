# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's scene download and the slim poll asset (Blender scenes
SC-UP-3, SC-UP-8, SC-UP-9, test 12, AC-4).
"""
import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from workers.models import Job, JobStatus
from workers.serializers.assets import JobAssetSerializer
from workers.storage import SceneStorage

from .file_answers import close_file_answer
from .scene_helpers import scene_asset
from .unreal_helpers import unreal_asset

pytestmark = pytest.mark.django_db


def _url(asset):
    return f'/api/assets/{asset.pk}/scene/'


def _job(asset, worker=None, status=JobStatus.RENDERING):
    return Job.objects.create(name=f'J{asset.pk}{status}', asset=asset, output_file_pattern='r_####.png',
                              status=status, assigned_worker=worker)


@pytest.fixture
def held(project, scene_roots, worker_with_token):
    worker, client = worker_with_token
    asset = scene_asset(project, kind='zip', content=b'PK\x03\x04' + b'z' * 100)
    _job(asset, worker)
    return asset, worker, client


def test_a_worker_holding_a_rendering_job_gets_the_exact_bytes(held):
    """SC-UP-8: 200, octet-stream, Content-Length, attachment named by the kind."""
    asset, _, client = held
    resp = client.get(_url(asset))
    assert resp.status_code == 200
    body = b''.join(resp.streaming_content)
    close_file_answer(resp)
    with open(asset.blend_file.path, 'rb') as stored:
        assert body == stored.read() and len(body) == 104
    assert resp['Content-Type'] == 'application/octet-stream'
    assert resp['Content-Length'] == '104'
    assert 'attachment' in resp['Content-Disposition'] and 'scene.zip' in resp['Content-Disposition']


@pytest.mark.parametrize('status', [JobStatus.QUEUED, JobStatus.DONE])
def test_a_job_not_rendering_gets_404(project, scene_roots, worker_with_token, status):
    worker, client = worker_with_token
    asset = scene_asset(project)
    _job(asset, worker, status)
    resp = client.get(_url(asset))
    assert (resp.status_code, resp.content) == (404, b'')


def test_another_worker_gets_404(held, make_worker_client):
    asset = held[0]
    _, other, _ = make_worker_client('other-host')
    assert other.get(_url(asset)).status_code == 404


def test_a_missing_file_or_asset_gets_404(held):
    asset, _, client = held
    asset.blend_file.storage.delete(asset.blend_file.name)
    assert client.get(_url(asset)).status_code == 404
    assert client.get('/api/assets/999999/scene/').status_code == 404


def test_a_shared_project_asset_gets_404(worker_with_token, scene_roots):
    worker, client = worker_with_token
    asset = unreal_asset()
    _job(asset, worker)
    assert client.get(_url(asset)).status_code == 404


def test_anonymous_and_admin_session_get_401_an_admin_token_403(held, admin_user):
    """SC-UP-8: the view has no session authentication; an admin token is not a worker's."""
    asset = held[0]
    assert APIClient().get(_url(asset)).status_code == 401
    session = APIClient()
    session.login(username='admin', password='testpass123')
    assert session.get(_url(asset)).status_code == 401
    token = APIClient()
    token.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=admin_user).key}')
    assert token.get(_url(asset)).status_code == 401


def test_no_media_url_serves_the_scene(held, admin_client):
    """SC-UP-3, AC-4: scene files are outside MEDIA_ROOT and have no URL."""
    asset = held[0]
    with pytest.raises(ValueError):
        SceneStorage().url(asset.blend_file.name)
    assert admin_client.get(f'/media/{asset.blend_file.name}').status_code == 404
    assert admin_client.get(f'/media/assets/{asset.blend_file.name}').status_code == 404


def test_the_poll_payload_asset_has_exactly_the_six_slim_fields(held):
    """SC-UP-9: no scene_info, no candidates, no URL on the worker's job payload."""
    asset, _, client = held
    job = Job.objects.get(asset=asset)
    resp = client.get(f'/api/jobs/{job.pk}/')
    assert resp.status_code == 200, resp.data
    assert resp.data['asset'] == {
        'id': asset.pk, 'name': asset.name, 'scene_kind': 'zip', 'scene_sha256': asset.scene_sha256,
        'scene_size': 104, 'blend_path': '',
    }


def test_an_unreal_job_payload_keeps_its_delivery_fields(scene_roots):
    """SC-UP-9 with the Unreal worker: a shared-project asset keeps what its worker reads."""
    data = JobAssetSerializer(unreal_asset()).data
    assert {'source_type', 'archive_path', 'uproject_path', 'archive_sha256', 'overlay_path',
            'overlay_sha256', 'project_details'} <= set(data)
    assert data['project_details']['unreal_cvar_overrides'] == {}


def test_the_schema_lists_only_the_slim_fields_as_required(admin_client):
    """Review D-M2: the Unreal delivery fields of ``JobAsset`` are optional in the OpenAPI schema."""
    schema = admin_client.get('/api/schema/', {'format': 'json'}).json()
    component = schema['components']['schemas']['JobAsset']
    assert set(component['required']) == set(JobAssetSerializer.SCENE_FIELDS)
    assert set(JobAssetSerializer.UNREAL_FIELDS) <= set(component['properties'])
