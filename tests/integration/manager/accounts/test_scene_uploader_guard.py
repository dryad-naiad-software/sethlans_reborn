# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
UR-SC-4: a scene keeps from its upload whether an admin uploaded it, until its project moves to another owner.
Its jobs go to the workers without the scene checks only when an admin uploaded it and the project's owner
is an active admin now.
"""
import io
import zipfile

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile

from tests.integration.manager.scene_helpers import ASSETS_URL, STUB_BLEND, scene_asset
from workers.models import Asset, Job
from workers.services.scene_info import runner, upload

from .helpers import client_token_client, make_project

pytestmark = pytest.mark.django_db
POLL = {'status': 'QUEUED', 'assigned_worker__isnull': 'true', 'available_versions': '4.2.19'}
FACT = 'uploaded_by_admin'
CHECKED = {'outside_files': [], 'outside_unchecked': 0}


@pytest.fixture(autouse=True)
def fast_read(monkeypatch):
    """A scene read that costs no child process."""
    monkeypatch.setattr(upload, 'read_scene', lambda *args: runner.ReadResult(dict(CHECKED)))


@pytest.fixture
def farm(world, worker_with_token):
    """``world`` with one project of the admin, and a worker that polls."""
    world.boss_project = make_project(world.boss, 'BossProject')
    world.poll = worker_with_token[1]
    return world


def _upload(client, project, name='NewScene', data=STUB_BLEND, file_name='scene.blend', **extra):
    response = client.post(ASSETS_URL, {
        'name': name, 'project': str(project.pk), **extra,
        'blend_file': SimpleUploadedFile(file_name, data, content_type='application/octet-stream')}, format='multipart')
    assert response.status_code == 201, response.content
    return Asset.objects.get(pk=response.json()['id'])


def _queue(asset):
    return Job.objects.create(name='GuardJob', asset=asset, output_file_pattern='//r/f_####.png')


def _guarded(farm, asset):
    """``scene_guard`` of the asset's waiting job, as the worker's poll gives it (a job is made when there is none)."""
    job = Job.objects.filter(asset=asset).first() or _queue(asset)
    response = farm.poll.get('/api/jobs/', POLL)
    assert response.status_code == 200, response.content
    return {row['id']: row['scene_guard'] for row in response.json()}[job.pk]


def _set_admin(farm, client, user, value):
    response = client.patch(f'/api/users/{user.pk}/', {'is_admin': value}, format='json')
    assert response.status_code == 200, response.content


@pytest.mark.parametrize('by_token', [False, True], ids=['web app', 'Blender add-on'])
@pytest.mark.parametrize('uploader, owner, stored, guarded', [
    ('boss', 'boss', True, False),
    ('boss', 'ann', True, True),
    ('ann', 'ann', False, True),
], ids=['an admin, own project', "an admin, a person's project", 'a person, own project'])
def test_the_upload_keeps_whether_an_admin_sent_it(farm, uploader, owner, stored, guarded, by_token):
    """UR-SC-4, UR-ED-3: the fact comes from the signed-in user or the token's user; both facts decide the guard."""
    user = farm.boss if uploader == 'boss' else farm.users['ann']
    if by_token:
        client = client_token_client(user, 'blender')
    else:
        client = farm.admin if uploader == 'boss' else farm.ann
    asset = _upload(client, farm.boss_project if owner == 'boss' else farm.ann_rows.project)
    assert (asset.uploaded_by_admin, _guarded(farm, asset)) == (stored, guarded)


def test_deleting_an_account_keeps_the_checks_on_its_scenes(farm):
    """UR-SC-4, UR-MG-5: the projects move to the admin; waiting jobs and later jobs on the scene stay guarded."""
    asset = _upload(farm.ann, farm.ann_rows.project)
    waiting = _queue(asset)
    assert farm.admin.delete(f"/api/users/{farm.users['ann'].pk}/").status_code == 200
    asset.refresh_from_db()
    assert asset.project.owner == farm.boss
    made = farm.admin.post('/api/jobs/', {'name': 'LaterJob', 'asset_id': asset.pk,
                                          'output_file_pattern': 'f_####.png'}, format='json')
    assert made.status_code == 201, made.content
    rows = {row['id']: row['scene_guard'] for row in farm.poll.get('/api/jobs/', POLL).json()}
    assert (rows[waiting.pk], rows[made.json()['id']]) == (True, True)


def test_an_admins_scene_in_a_deleted_persons_project_stays_guarded(farm):
    """UR-SC-4: the person's waiting job keeps the checks, whoever uploaded the scene; other scenes are untouched."""
    asset = _upload(farm.admin, farm.ann_rows.project)
    own = _upload(farm.admin, farm.boss_project, 'OwnScene')
    bobs = _upload(farm.admin, farm.bob_rows.project, 'SceneForBob')
    made = farm.ann.post('/api/jobs/', {'name': 'AnnsJob', 'asset_id': asset.pk, 'output_file_pattern': 'f_####.png',
                                        'render_settings': {'render.filepath': '/elsewhere/f'}}, format='json')
    assert made.status_code == 201, made.content
    assert _guarded(farm, asset) is True
    assert farm.admin.delete(f"/api/users/{farm.users['ann'].pk}/").status_code == 200
    assert (_guarded(farm, asset), _guarded(farm, own)) == (True, False)
    bobs.refresh_from_db()
    assert bobs.uploaded_by_admin is True
    fresh = _upload(farm.admin, asset.project, 'FreshScene')  # uploaded after the move: an admin's again
    assert _guarded(farm, fresh) is False


def test_a_person_made_an_admin_leaves_the_earlier_scenes_guarded(farm):
    """UR-SC-4: the stored fact is of the upload; only a scene uploaded as an admin goes out unchecked."""
    early = _upload(farm.ann, farm.ann_rows.project, 'EarlyScene')
    _set_admin(farm, farm.admin, farm.users['ann'], True)
    late = _upload(client_token_client(farm.users['ann'], 'blender'), farm.ann_rows.project, 'LateScene')
    assert (_guarded(farm, early), _guarded(farm, late)) == (True, False)


def test_an_admin_who_loses_the_role_is_guarded_by_the_owner_rule(farm):
    """UR-SC-4: the fact stays, the owner is judged now; with the role back the scene goes out as before."""
    asset = _upload(farm.admin, farm.boss_project)
    _set_admin(farm, farm.admin, farm.users['bob'], True)
    _set_admin(farm, farm.bob, farm.boss, False)
    assert _guarded(farm, asset) is True
    _set_admin(farm, farm.bob, farm.boss, True)
    asset.refresh_from_db()
    assert (asset.uploaded_by_admin, _guarded(farm, asset)) == (True, False)


def test_an_admin_demoted_during_the_upload_counts_as_a_person(farm, monkeypatch):
    """UR-SC-4: the role comes from the user row locked at the insert, not from the start of the request."""
    def demote(*args):
        get_user_model().objects.filter(pk=farm.boss.pk).update(is_staff=False, is_superuser=False)
        return runner.ReadResult(dict(CHECKED))
    monkeypatch.setattr(upload, 'read_scene', demote)
    assert _upload(farm.admin, farm.boss_project).uploaded_by_admin is False


def _two_blends():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        for name in ('a.blend', 'b.blend'):
            zf.writestr(name, STUB_BLEND)
    return buffer.getvalue()


@pytest.mark.parametrize('uploader, stored', [('ann', False), ('admin', True)])
def test_choosing_and_reading_again_change_no_uploader(farm, monkeypatch, uploader, stored):
    """UR-SC-4: an admin's choose-blend and read-scene do not make a person's scene an admin's; nor the reverse."""
    asset = _upload(getattr(farm, uploader), farm.ann_rows.project, data=_two_blends(), file_name='pack.zip')
    actor = farm.admin if uploader == 'ann' else farm.ann
    monkeypatch.setattr(upload, 'read_scene', lambda *args: runner.ReadResult(None, runner.BUSY))
    url = f'{ASSETS_URL}{asset.pk}/'
    assert actor.post(f'{url}choose-blend/', {'blend_path': 'a.blend'}, format='json').json()['scene_status'] == 'failed'
    monkeypatch.setattr(upload, 'read_scene', lambda *args: runner.ReadResult(dict(CHECKED)))
    assert actor.post(f'{url}read-scene/').json()['scene_status'] == 'ready'
    asset.refresh_from_db()
    assert asset.uploaded_by_admin is stored


def test_an_unknown_uploader_is_guarded(farm):
    """UR-SC-4: a row that does not say an admin uploaded it is guarded, in an admin's project too."""
    assert _guarded(farm, scene_asset(farm.boss_project, info=CHECKED)) is True


def test_the_fact_cannot_be_sent_and_is_not_shown(farm):
    """UR-SC-4: sent on create or by an admin's PATCH it changes nothing; no answer about the scene or a job has it."""
    asset = _upload(farm.ann, farm.ann_rows.project, **{FACT: 'true'})
    job = _queue(asset)
    patched = farm.admin.patch(f'{ASSETS_URL}{asset.pk}/', {FACT: 'true', 'name': 'Renamed'}, format='multipart')
    assert patched.status_code == 200, patched.content
    asset.refresh_from_db()
    assert (asset.name, asset.uploaded_by_admin) == ('Renamed', False)
    for client in (farm.ann, farm.admin):
        for url in (f'{ASSETS_URL}{asset.pk}/', ASSETS_URL, f'/api/jobs/{job.pk}/'):
            response = client.get(url)
            assert response.status_code == 200 and FACT not in response.content.decode()
