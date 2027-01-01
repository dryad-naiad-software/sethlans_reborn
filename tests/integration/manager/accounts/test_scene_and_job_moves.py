# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SC-4: an edit of a scene writes only what was sent. #930: no scene or job leaves its project."""
import pytest
from rest_framework.exceptions import NotFound, ValidationError

from tests.integration.manager.scene_helpers import ASSETS_URL, scene_asset
from workers.models import Asset, Job, Project
from workers.serializers import AssetSerializer

from .helpers import make_project

pytestmark = pytest.mark.django_db


def _edit(asset, **fields):
    """The serializer's update of ``asset`` as it was read; ``change`` runs after the checks, before the save."""
    change = fields.pop('change', lambda: None)
    serializer = AssetSerializer(asset, data=fields, partial=True)
    serializer.fields['project'].get_queryset = Project.objects.all  # no request here: the scope is not under test
    serializer.is_valid(raise_exception=True)
    change()
    return serializer.save()


def _admins_scene(project, name='SceneA'):
    asset = scene_asset(project, name)
    Asset.objects.filter(pk=asset.pk).update(uploaded_by_admin=True)
    return Asset.objects.get(pk=asset.pk)


@pytest.mark.parametrize('same_project', [False, True], ids=['name', 'name and its own project'])
def test_an_edit_does_not_write_back_a_cleared_uploader(world, same_project):
    """UR-SC-4: the scene was read before the flag was cleared; the edit saves the new name, not the old flag."""
    project = world.ann_rows.project
    stale = _admins_scene(project)
    Asset.objects.filter(pk=stale.pk).update(uploaded_by_admin=False)
    _edit(stale, name='Renamed', **({'project': str(project.pk)} if same_project else {}))
    row = Asset.objects.get(pk=stale.pk)
    assert (row.name, row.uploaded_by_admin, row.project) == ('Renamed', False, project)


def test_an_edit_of_a_scene_deleted_meanwhile_is_404_and_does_not_bring_it_back(world):
    """UR-SC-4: writing only the sent fields needs the row; it is not inserted again."""
    asset = _admins_scene(world.ann_rows.project)
    with pytest.raises(NotFound):
        _edit(asset, name='Renamed', change=lambda: Asset.objects.filter(pk=asset.pk).delete())
    assert not Asset.objects.filter(pk=asset.pk).exists()


def test_a_rename_that_loses_a_race_is_the_taken_name_400(world):
    """UR-OW-5: the name was taken after the check: the 400 under name, not a 500."""
    asset = _admins_scene(world.ann_rows.project)
    with pytest.raises(ValidationError) as refused:
        _edit(asset, name='Wanted', change=lambda: scene_asset(world.ann_rows.project, 'Wanted'))
    assert refused.value.detail == {'name': ['asset with this name already exists.']}


@pytest.mark.parametrize('owner', ['ann', 'bob'])
def test_a_scene_stays_in_its_project(world, owner):
    """#930: its file and its pictures lie in the project's folders and go with that project: 400, whoever owns
    the other project, and nothing is written; its own project may be sent."""
    asset, project = world.ann_rows.asset, world.ann_rows.project
    other = make_project(world.users[owner], 'OtherProject')
    url = f'{ASSETS_URL}{asset.pk}/'
    refused = world.admin.patch(url, {'name': 'Renamed', 'project': str(other.pk)}, format='multipart')
    assert (refused.status_code, refused.json()) == (400, {'project': ["Cannot move an asset to another project."]})
    row = Asset.objects.get(pk=asset.pk)
    assert (row.name, row.project) == (asset.name, project)
    accepted = world.admin.put(url, {'name': 'Renamed', 'project': str(project.pk)}, format='multipart')
    assert (accepted.status_code, accepted.json()['name']) == (200, 'Renamed')


@pytest.mark.parametrize('owner', ['ann', 'boss'])
def test_a_job_changes_its_scene_only_inside_its_project(world, owner):
    """#930: its pictures lie in the project's folders. UR-SC-4: another owner's scene has other rules."""
    job = world.ann_rows.job
    user = world.boss if owner == 'boss' else world.users[owner]
    other = _admins_scene(make_project(user, 'OtherProject'))
    sibling = scene_asset(world.ann_rows.project, 'Sibling')
    url = f'/api/jobs/{job.pk}/'
    refused = world.admin.patch(url, {'asset_id': other.pk}, format='json')
    assert (refused.status_code, refused.json()) == (
        400, {'asset_id': ["Cannot move a job to an asset of another project."]})
    assert Job.objects.get(pk=job.pk).asset == world.ann_rows.asset
    assert world.admin.patch(url, {'asset_id': sibling.pk}, format='json').status_code == 200
    assert Job.objects.get(pk=job.pk).asset == sibling


def test_an_admins_patch_of_a_scene_still_answers_the_new_values(world):
    """UR-OW-5: the route keeps working with one sent field, and with none."""
    url = f'{ASSETS_URL}{world.ann_rows.asset.pk}/'
    assert world.admin.patch(url, {'name': 'NewName'}, format='multipart').json()['name'] == 'NewName'
    assert world.admin.patch(url, {}, format='multipart').json()['name'] == 'NewName'
