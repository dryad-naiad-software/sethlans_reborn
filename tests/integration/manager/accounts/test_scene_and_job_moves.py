# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SC-4: an edit of a scene writes only what was sent, and a job or scene moves only between projects of one owner."""
import pytest
from rest_framework.exceptions import NotFound, ValidationError

from tests.integration.manager.scene_helpers import ASSETS_URL, scene_asset
from workers.models import Asset, Job, Project
from workers.serializers import AssetSerializer, assets
from workers.services.scene_limit import PROJECT_GONE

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


@pytest.mark.parametrize('moved', [False, True], ids=['rename', 'rename and move'])
def test_an_edit_does_not_write_back_a_cleared_uploader(world, moved):
    """UR-SC-4: the scene was read before the flag was cleared; the edit saves the new name, not the old flag."""
    stale = _admins_scene(world.ann_rows.project)
    Asset.objects.filter(pk=stale.pk).update(uploaded_by_admin=False)
    target = make_project(world.users['ann'], 'AnnSecond')
    _edit(stale, name='Renamed', **({'project': str(target.pk)} if moved else {}))
    row = Asset.objects.get(pk=stale.pk)
    assert (row.name, row.uploaded_by_admin) == ('Renamed', False)
    assert row.project == (target if moved else world.ann_rows.project)


def test_an_edit_of_a_scene_deleted_meanwhile_is_404_and_does_not_bring_it_back(world):
    """UR-SC-4: writing only the sent fields needs the row; it is not inserted again."""
    asset = _admins_scene(world.ann_rows.project)
    with pytest.raises(NotFound):
        _edit(asset, name='Renamed', change=lambda: Asset.objects.filter(pk=asset.pk).delete())
    assert not Asset.objects.filter(pk=asset.pk).exists()


def test_a_scene_move_locks_both_projects_in_pk_order(world, monkeypatch):
    """UR-SC-4: the old and the new Project row are locked before the save, lowest pk first.

    The database says which pk is lowest: MariaDB orders a UUID differently from Python. The query has to ask for
    the order, because without it the rows may come in pk order by chance.
    """
    asset = _admins_scene(world.ann_rows.project)
    target = make_project(world.users['ann'], 'AnnSecond')
    old_pk = world.ann_rows.project.pk
    in_pk_order = list(Project.objects.filter(pk__in=[old_pk, target.pk]).order_by('pk').values_list('pk', flat=True))
    locked = []
    real = assets.lock_own_rows

    def spy(queryset):
        project_now = Asset.objects.get(pk=asset.pk).project_id
        locked.append((queryset.query.order_by, [row.pk for row in queryset], project_now))
        return real(queryset)
    monkeypatch.setattr(assets, 'lock_own_rows', spy)
    _edit(asset, project=str(target.pk))
    assert locked == [(('pk',), in_pk_order, old_pk)]


@pytest.mark.parametrize('change, text', [
    (lambda target, bob: Project.objects.filter(pk=target.pk).delete(), PROJECT_GONE),
    (lambda target, bob: Project.objects.filter(pk=target.pk).update(owner=bob), assets.OTHER_OWNER),
], ids=['gone', 'other owner'])
def test_a_scene_move_is_checked_again_under_the_lock(world, change, text):
    """UR-SC-4: the new project was deleted or changed its owner after the first check: 400, nothing moves."""
    asset = _admins_scene(world.ann_rows.project)
    target = make_project(world.users['ann'], 'AnnSecond')
    with pytest.raises(ValidationError) as refused:
        _edit(asset, project=str(target.pk), change=lambda: change(target, world.users['bob']))
    assert refused.value.detail == {'project': [text]}
    assert Asset.objects.get(pk=asset.pk).project == world.ann_rows.project


def test_a_job_moves_only_to_a_scene_of_the_same_owner(world):
    """UR-SC-4: an admin may move a job inside its project, not to another owner's scene, whose rules differ."""
    job = world.ann_rows.job
    own = _admins_scene(make_project(world.boss, 'BossProject'))
    sibling = scene_asset(world.ann_rows.project, 'Sibling')
    url = f'/api/jobs/{job.pk}/'
    refused = world.admin.patch(url, {'asset_id': own.pk}, format='json')
    assert (refused.status_code, refused.json()) == (
        400, {'asset_id': ["Cannot move a job to a scene of another owner."]})
    assert Job.objects.get(pk=job.pk).asset == world.ann_rows.asset
    assert world.admin.patch(url, {'asset_id': sibling.pk}, format='json').status_code == 200
    assert Job.objects.get(pk=job.pk).asset == sibling


def test_an_admins_patch_of_a_scene_still_answers_the_new_values(world):
    """UR-OW-5: the route keeps working with one sent field, and with none."""
    url = f'{ASSETS_URL}{world.ann_rows.asset.pk}/'
    assert world.admin.patch(url, {'name': 'NewName'}, format='multipart').json()['name'] == 'NewName'
    assert world.admin.patch(url, {}, format='multipart').json()['name'] == 'NewName'
