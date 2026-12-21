# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-1 (owner) and UR-OW-5 (names unique per owner and per project)."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction

from workers.models import Asset, Project
from workers.refusals import Refusal
from workers.services import accounts as account_services
from workers.services.accounts import lock_active_person

from .helpers import make_project, make_user, sign_in

pytestmark = pytest.mark.django_db

BLEND = b'BLENDER' + b'\x00' * 57
TAKEN_PROJECT = ['project with this name already exists.']
TAKEN_ASSET = ['asset with this name already exists.']


@pytest.fixture
def admin_client(default_version):
    return sign_in(make_user('boss', staff=True))


def create_project(client, name='Alpha'):
    return client.post('/api/projects/', {'name': name}, format='json')


def upload(client, project, name='Scene1'):
    blend = SimpleUploadedFile('scene.blend', BLEND, content_type='application/octet-stream')
    return client.post('/api/assets/', {'name': name, 'project': str(project.pk), 'blend_file': blend},
                       format='multipart')


def test_create_sets_the_owner_and_admins_read_it(admin_client):
    """UR-OW-1: the caller owns the new project, and an admin's answer carries owner_username."""
    response = create_project(admin_client)
    assert response.status_code == 201
    assert response.json()['owner_username'] == 'boss'
    assert Project.objects.get(name='Alpha').owner.username == 'boss'
    assert admin_client.get('/api/projects/').json()[0]['owner_username'] == 'boss'


def test_owner_username_is_not_in_nested_copies(admin_client):
    """UR-OW-1: the owner is on the project answer, never in project_details of an asset."""
    project = Project.objects.get(pk=create_project(admin_client).json()['id'])
    detail = upload(admin_client, project).json()['project_details']
    assert 'owner_username' not in detail


def test_the_owner_row_is_locked_and_must_still_be_an_active_person(mocker):
    """UR-OW-1: perform_create locks the caller's user row, then refuses an account that is no longer a person."""
    ann = make_user('ann')
    lock = mocker.spy(account_services, 'lock_own_rows')
    with transaction.atomic():
        assert lock_active_person(ann).pk == ann.pk
    assert lock.call_count == 1
    ann.is_active = False
    ann.save(update_fields=['is_active'])
    with pytest.raises(Refusal) as refused:
        lock_active_person(ann)
    assert (refused.value.status_code, refused.value.detail['code']) == (403, 'account_inactive')


def test_the_owner_cannot_be_set_or_changed_through_the_body(admin_client):
    """UR-OW-1: owner is no input: a body value is ignored on create and on update."""
    ann = make_user('ann')
    response = admin_client.post('/api/projects/', {'name': 'Alpha', 'owner': ann.pk}, format='json')
    project = Project.objects.get(pk=response.json()['id'])
    assert project.owner.username == 'boss'
    admin_client.patch(f'/api/projects/{project.pk}/', {'owner': ann.pk}, format='json')
    project.refresh_from_db()
    assert project.owner.username == 'boss'


def test_a_project_name_is_unique_per_owner(admin_client):
    """UR-OW-5: the same owner cannot reuse a name; another owner can; the 400 keeps today's text."""
    assert create_project(admin_client).status_code == 201
    taken = create_project(admin_client)
    assert (taken.status_code, taken.json()) == (400, {'name': TAKEN_PROJECT})
    make_project(make_user('ann'), 'Alpha')  # another owner: fine at the database too


def test_renaming_to_a_taken_name_is_the_same_400(admin_client):
    """UR-OW-5: a rename to a name the owner has is the same 400; the project's own name is fine."""
    first = create_project(admin_client, 'Alpha').json()['id']
    create_project(admin_client, 'Bravo')
    response = admin_client.patch(f'/api/projects/{first}/', {'name': 'Bravo'}, format='json')
    assert (response.status_code, response.json()) == (400, {'name': TAKEN_PROJECT})
    assert admin_client.patch(f'/api/projects/{first}/', {'name': 'Alpha'}, format='json').status_code == 200


def test_a_lost_race_on_the_project_name_is_the_same_400(admin_client, mocker):
    """UR-OW-5: when the check passes and the constraint fires, the IntegrityError becomes the same 400."""
    create_project(admin_client)
    mocker.patch('workers.serializers.projects.check_name_free')
    response = create_project(admin_client)
    assert (response.status_code, response.json()) == (400, {'name': TAKEN_PROJECT})
    assert Project.objects.filter(name='Alpha').count() == 1


def test_the_database_holds_the_project_rule():
    """UR-OW-5: Project unique per (owner, name) in the database."""
    ann = make_user('ann')
    make_project(ann, 'Alpha')
    with pytest.raises(IntegrityError), transaction.atomic():
        make_project(ann, 'Alpha')


def test_project_updates_write_only_the_sent_fields(admin_client, mocker):
    """UR-OW-1: a Project save is always update_fields (the owner column is never rewritten by a stale row)."""
    project_id = create_project(admin_client).json()['id']
    save = mocker.spy(Project, 'save')
    admin_client.patch(f'/api/projects/{project_id}/', {'name': 'Renamed'}, format='json')
    admin_client.patch(f'/api/projects/{project_id}/', {}, format='json')
    assert save.call_count == 1 and save.call_args.kwargs['update_fields'] == ['name']


def test_an_asset_name_is_unique_per_project(admin_client, scene_roots):
    """UR-OW-5: the same asset name in two projects is fine; twice in one project is the 400 under name."""
    owner = make_user('ann')
    first, second = make_project(owner, 'Alpha'), make_project(owner, 'Bravo')
    assert upload(admin_client, first).status_code == 201
    assert upload(admin_client, second).status_code == 201
    taken = upload(admin_client, first)
    assert (taken.status_code, taken.json()) == (400, {'name': TAKEN_ASSET})


@pytest.mark.django_db(transaction=True)  # autocommit, as a scene upload runs (FR-PM-8)
def test_a_lost_race_on_the_asset_name_is_the_same_400(admin_client, scene_roots, mocker):
    """UR-OW-5: an IntegrityError on (project, name) is the taken-name 400, not a 500."""
    project = make_project(make_user('ann'))
    assert upload(admin_client, project).status_code == 201
    mocker.patch('workers.serializers.assets.check_name_free')
    response = upload(admin_client, project)
    assert (response.status_code, response.json()) == (400, {'name': TAKEN_ASSET})
    assert Asset.objects.filter(project=project).count() == 1
    stored = [path for path in scene_roots[0].rglob('*') if path.is_file()]
    assert [path.name for path in stored] == [Asset.objects.get(project=project).blend_file.name.rsplit('/', 1)[-1]]


def test_an_asset_cannot_move_to_a_project_of_another_owner(admin_client, scene_roots):
    """UR-OW-5: moving an asset to a project of another owner is refused; the same owner's project is fine."""
    ann, bob = make_user('ann'), make_user('bob')
    mine, also_mine, theirs = make_project(ann, 'Alpha'), make_project(ann, 'Bravo'), make_project(bob, 'Alpha')
    asset_id = upload(admin_client, mine).json()['id']
    refused = admin_client.patch(f'/api/assets/{asset_id}/', {'project': str(theirs.pk)}, format='multipart')
    assert refused.status_code == 400 and 'project' in refused.json()
    assert admin_client.patch(f'/api/assets/{asset_id}/', {'project': str(also_mine.pk)}, format='multipart'
                              ).status_code == 200


def test_moving_an_asset_onto_a_taken_name_is_the_taken_400(admin_client, scene_roots):
    """UR-OW-5: a move whose name is taken in the target project is the same 400 under name."""
    owner = make_user('ann')
    first, second = make_project(owner, 'Alpha'), make_project(owner, 'Bravo')
    moving = upload(admin_client, first).json()['id']
    upload(admin_client, second)
    response = admin_client.patch(f'/api/assets/{moving}/', {'project': str(second.pk)}, format='multipart')
    assert (response.status_code, response.json()) == (400, {'name': TAKEN_ASSET})
