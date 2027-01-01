# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-DO-6: a user's scenes may not pass the limit; admins are exempt (checks one, two and the last)."""
import logging

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.test.utils import CaptureQueriesContext

from sethlans_manager import disk_reserve
from tests.integration.manager.scene_helpers import ASSETS_URL, files_under, scene_asset
from workers.constants_scene import MAX_SCENE_FILE_SIZE
from workers.models import Asset, ManagerSettings, Project
from workers.renderers.blender import BlenderStrategy
from workers.services import scene_limit
from workers.services.scene_limit import PROJECT_GONE
from workers.services.scene_info import runner, upload

from .helpers import browser, client_token_client, make_project

pytestmark = pytest.mark.django_db
GB = 1000  # one "GB" is a thousand bytes here, so the edges are reachable with small files
ANN_USED = 64  # Ann's scene in the ``world`` fixture


@pytest.fixture(autouse=True)
def small_gb_and_fast_read(monkeypatch):
    """A tiny GB, and a scene read that costs no child process."""
    monkeypatch.setattr(scene_limit, 'BYTES_PER_GB', GB)
    monkeypatch.setattr(upload, 'read_scene', lambda *args: runner.ReadResult({'scene_name': 'Scene'}))


def set_limit(gb):
    ManagerSettings.objects.update_or_create(pk=1, defaults={'user_scene_limit_gb': gb})


def blend(size):
    return b'BLENDER-v405' + b'\x00' * (size - 12)


def post(client, project, size, name='NewScene'):
    body = {'name': name, 'project': str(project.pk),
            'blend_file': SimpleUploadedFile('scene.blend', blend(size), content_type='application/octet-stream')}
    return client.post(ASSETS_URL, body, format='multipart')


def refused(response):
    body = response.json()
    return response.status_code, str(body.get('code'))


def scene_files(settings):
    """Every file under SCENE_ROOT, to compare before and after a call."""
    return set(files_under(settings.SCENE_ROOT))


def test_the_second_check_refuses_over_the_limit_and_names_it(world, settings):
    """UR-DO-6: used + new over the limit is 400 ``scene_limit``, the detail names the limit; nothing stored."""
    set_limit(1)
    before = scene_files(settings)
    response = post(world.ann, world.ann_rows.project, GB - ANN_USED + 1)
    assert refused(response) == (400, 'scene_limit')
    assert '1 GB' in response.json()['detail']
    assert Asset.objects.filter(name='NewScene').count() == 0
    assert scene_files(settings) == before


def test_a_page_learns_the_reason_before_it_sends(world, monkeypatch):
    """The upload's own checks by size alone: room to the byte, the limit, the largest file, a full disk."""
    def ask(size):
        answer = world.ann.get(f'{ASSETS_URL}upload-check/', {'size': size})
        return answer.status_code, answer.data and dict(answer.data)

    set_limit(1)
    assert ask(GB - ANN_USED) == (204, None)
    status, body = ask(GB - ANN_USED + 1)
    assert (status, body['code']) == (400, 'scene_limit') and '1 GB' in body['detail']
    assert ask(MAX_SCENE_FILE_SIZE + 1) == (400, {'blend_file': ['File exceeds 10240MB limit.']})
    assert ask('')[0] == ask(-1)[0] == 400
    monkeypatch.setattr(disk_reserve, 'free_bytes', lambda _folder: 0)
    levels = []
    monkeypatch.setattr(disk_reserve.logger, 'log', lambda level, *_args: levels.append(level))
    assert ask(1) == (507, {'code': 'disk_full', 'detail': disk_reserve.DISK_FULL_TEXT})
    assert levels == [logging.DEBUG]  # only asked: no warning, which an upload that is refused writes


def test_exactly_at_the_limit_is_allowed(world):
    """UR-DO-6: used + new equal to the limit passes; one byte more does not."""
    set_limit(1)
    assert post(world.ann, world.ann_rows.project, GB - ANN_USED).status_code == 201
    assert refused(post(world.ann, world.ann_rows.project, 12, name='OneMore')) == (400, 'scene_limit')


def test_an_admin_is_exempt(world):
    """UR-DO-6: an admin uploads far past the limit."""
    set_limit(1)
    project = make_project(world.boss, 'BossProject')
    assert post(world.admin, project, 5 * GB).status_code == 201


def test_a_scene_whose_read_failed_counts(world):
    """UR-DO-6: a failed read keeps its ``scene_size`` in the sum."""
    set_limit(1)
    scene_asset(world.ann_rows.project, 'Broken', status='failed', content=blend(900))
    assert refused(post(world.ann, world.ann_rows.project, 100)) == (400, 'scene_limit')
    assert post(world.ann, world.ann_rows.project, 36).status_code == 201


def test_an_admin_demoted_meanwhile_is_decided_as_a_person(world, monkeypatch, settings):
    """UR-DO-6: the role is read from the locked row; a demoted admin is over the limit and the file is removed."""
    set_limit(1)
    project = make_project(world.boss, 'BossProject')
    scene_asset(project, 'BossScene', content=blend(950))

    def demote(*args):
        get_user_model().objects.filter(pk=world.boss.pk).update(is_staff=False, is_superuser=False)
        return runner.ReadResult({'scene_name': 'Scene'})
    monkeypatch.setattr(upload, 'read_scene', demote)
    before = scene_files(settings)
    response = post(world.admin, project, 100)
    assert refused(response) == (400, 'scene_limit')
    assert not Asset.objects.filter(name='NewScene').exists()
    assert scene_files(settings) == before


def test_an_admin_demoted_meanwhile_cannot_upload_into_anothers_project(world, monkeypatch, settings):
    """UR-DO-6: a demoted admin is a person now; another person's project is gone for them, and the file is removed."""
    set_limit(None)

    def demote(*args):
        get_user_model().objects.filter(pk=world.boss.pk).update(is_staff=False, is_superuser=False)
        return runner.ReadResult({'scene_name': 'Scene'})
    monkeypatch.setattr(upload, 'read_scene', demote)
    before = scene_files(settings)
    response = post(world.admin, world.ann_rows.project, 100)
    assert (response.status_code, response.json()) == (400, {'project': [PROJECT_GONE]})
    assert not Asset.objects.filter(name='NewScene').exists()
    assert scene_files(settings) == before


def test_a_person_deactivated_meanwhile_is_refused_and_the_file_goes(world, monkeypatch, settings):
    """UR-DO-6: a person deactivated during the read is refused under the lock; the stored file is removed."""
    set_limit(None)

    def deactivate(*args):
        get_user_model().objects.filter(pk=world.users['ann'].pk).update(is_active=False)
        return runner.ReadResult({'scene_name': 'Scene'})
    monkeypatch.setattr(upload, 'read_scene', deactivate)
    before = scene_files(settings)
    response = post(world.ann, world.ann_rows.project, 100)
    assert refused(response) == (403, 'account_inactive')
    assert not Asset.objects.filter(name='NewScene').exists()
    assert scene_files(settings) == before


def test_an_upload_in_progress_does_not_count(world, monkeypatch):
    """UR-DO-6: while a scene is being read it has no row, so the sum is still what it was."""
    set_limit(1)
    seen = []

    def read(*args):
        seen.append(scene_limit.used_bytes(world.users['ann']))
        return runner.ReadResult({'scene_name': 'Scene'})
    monkeypatch.setattr(upload, 'read_scene', read)
    assert post(world.ann, world.ann_rows.project, 100).status_code == 201
    assert seen == [ANN_USED]


def test_the_sum_covers_every_project_the_caller_owns(world):
    """UR-DO-6: scenes in another project of the caller count; someone else's do not."""
    set_limit(1)
    other = make_project(world.users['ann'], 'AnnSecond')
    scene_asset(other, 'Elsewhere', content=blend(800))
    scene_asset(world.bob_rows.project, 'BobBig', content=blend(5000))
    assert refused(post(world.ann, world.ann_rows.project, 200)) == (400, 'scene_limit')
    assert post(world.ann, world.ann_rows.project, 136).status_code == 201


def test_the_early_check_refuses_before_the_body_is_parsed(world, monkeypatch, scene_roots):
    """UR-DO-6, first check: ``Content-Length`` less the overhead already passes the limit; nothing is parsed."""
    set_limit(1)

    def not_called(*args):
        raise AssertionError('the body was parsed or the size check was reached')
    monkeypatch.setattr(scene_limit, 'check_size', not_called)
    monkeypatch.setattr('workers.upload_hashing.HashingTemporaryFileUploadHandler.new_file', not_called)
    response = post(world.ann, world.ann_rows.project, scene_limit.FORM_OVERHEAD + 2 * GB)
    assert refused(response) == (400, 'scene_limit')
    assert files_under(scene_roots[1]) == []  # nothing reached the upload folder


def test_a_client_token_is_checked_right_after_authentication(world, monkeypatch):
    """UR-DO-6, first check, Blender add-on: a bad token is 401 first, a good one is refused before the body is parsed."""
    set_limit(1)
    monkeypatch.setattr(scene_limit, 'check_size', lambda *args: (_ for _ in ()).throw(AssertionError('parsed')))
    size = scene_limit.FORM_OVERHEAD + 2 * GB
    addon = client_token_client(world.users['ann'], 'blender')
    assert refused(post(addon, world.ann_rows.project, size)) == (400, 'scene_limit')
    addon.credentials(HTTP_AUTHORIZATION='Bearer sbt_notatoken')
    assert post(addon, world.ann_rows.project, size).status_code == 401


def test_a_client_token_upload_within_the_limit_is_created(world):
    """UR-DO-6: the add-on's upload under the limit is 201."""
    set_limit(1)
    addon = client_token_client(world.users['ann'], 'blender')
    assert post(addon, world.ann_rows.project, 100).status_code == 201


def test_the_last_check_refuses_what_filled_the_limit_meanwhile(world, monkeypatch, settings):
    """UR-DO-6, last check: another upload fills the limit after the second check; refused, file removed."""
    set_limit(1)
    project = world.ann_rows.project

    def fill_meanwhile(*args):
        scene_asset(project, 'Concurrent', content=blend(900))
        return runner.ReadResult({'scene_name': 'Scene'})
    monkeypatch.setattr(upload, 'read_scene', fill_meanwhile)
    before = scene_files(settings)
    assert refused(post(world.ann, project, 100)) == (400, 'scene_limit')
    assert not Asset.objects.filter(name='NewScene').exists()
    assert len(scene_files(settings) - before) == 1  # only the concurrent upload's file; ours was removed


def test_the_last_step_runs_with_no_limit_set_user_rows_first(world):
    """UR-DO-6: with no limit the upload is allowed and the user rows are still locked before the project read."""
    set_limit(None)
    with CaptureQueriesContext(connection) as queries:
        assert post(world.ann, world.ann_rows.project, 100).status_code == 201
    sql = [q['sql'].lower() for q in queries]
    users = f"from {connection.ops.quote_name(get_user_model()._meta.db_table)}".lower()
    projects = f"from {connection.ops.quote_name(Project._meta.db_table)}".lower()
    assets = f"insert into {connection.ops.quote_name(Asset._meta.db_table)}".lower()
    user_lock = next(i for i, s in enumerate(sql) if users in s and ' in (' in s)
    reread = next(i for i, s in enumerate(sql) if i > user_lock and projects in s)
    insert = next(i for i, s in enumerate(sql) if s.startswith(assets))
    assert user_lock < reread < insert


def test_a_project_that_moved_meanwhile_is_400_and_the_file_goes(world, monkeypatch, settings):
    """UR-DO-6: no longer the caller's reads as gone; the stored file is removed, the project's folder stays."""
    project = world.ann_rows.project

    def move(*args):
        Project.objects.filter(pk=project.pk).update(owner=world.users['bob'])
        return runner.ReadResult({'scene_name': 'Scene'})
    monkeypatch.setattr(upload, 'read_scene', move)
    before = scene_files(settings)
    response = post(world.ann, project, 100)
    assert (response.status_code, response.json()) == (400, {'project': [PROJECT_GONE]})
    assert not Asset.objects.filter(name='NewScene').exists()
    assert scene_files(settings) == before  # the project's folder and its scene stay


def test_an_integrity_error_removes_the_stored_file(world, monkeypatch, settings):
    """UR-DO-6: a failed insert or commit (here after the insert) removes the file and leaves no row."""
    def boom(self, asset):
        raise IntegrityError('boom')
    monkeypatch.setattr(BlenderStrategy, 'after_asset_create', boom)
    before = scene_files(settings)
    with pytest.raises(IntegrityError):
        post(world.ann, world.ann_rows.project, 100)
    assert not Asset.objects.filter(name='NewScene').exists()
    assert scene_files(settings) == before


def test_a_person_not_signed_in_is_not_told_about_the_limit(world):
    """UR-DO-6: an anonymous caller is 401, never a scene_limit answer."""
    set_limit(1)
    client = browser()
    assert post(client, world.ann_rows.project, scene_limit.FORM_OVERHEAD + 2 * GB).status_code in (401, 403)
