# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for a taken name of a job, an animation or a tiled job: a plain 400 under ``name`` (#879).

SQLite has one writer, so "at the same moment" is the other row committed between the check and the insert.
"""

import pytest
from django.db import IntegrityError

from workers.models import Animation, Asset, Job, TiledJob
from workers.serializers import name_checks

from .priority_helpers import ANIMATIONS, TILED_JOBS, animation_body, tiled_body

pytestmark = pytest.mark.django_db
JOBS = '/api/jobs/'


def job_body(_project, asset, **extra):
    return {'name': 'Single879', 'asset_id': asset.pk, 'output_file_pattern': '//f_####.png', **extra}


KINDS = {'job': (JOBS, job_body, Job), 'animation': (ANIMATIONS, animation_body, Animation),
         'tiled job': (TILED_JOBS, tiled_body, TiledJob)}
EACH = pytest.mark.parametrize('kind', list(KINDS))


def create(client, kind, project, asset, name):
    url, body, _model = KINDS[kind]
    return client.post(url, body(project, asset, name=name), format='json')


def assert_taken(answer, kind):
    assert (answer.status_code, answer.data) == (400, {'name': [f'{kind} with this name already exists.']})


@pytest.fixture
def check_sees_nothing(monkeypatch):
    """The other request commits after this one's check."""
    monkeypatch.setattr(name_checks, 'check_name_free', lambda *_args, **_kwargs: None)


@pytest.fixture(params=['checked', 'at the same moment'])
def moment(request, monkeypatch):
    if request.param != 'checked':
        return request.getfixturevalue('check_sees_nothing')

    def not_needed(exc, *_args):
        raise AssertionError('the check before the insert did not see the name') from exc
    monkeypatch.setattr(name_checks, 'raise_if_name_taken', not_needed)


@pytest.fixture(params=['checked', 'at the same moment'])
def update_moment(request):
    if request.param != 'checked':
        request.getfixturevalue('check_sees_nothing')


@EACH
def test_a_taken_name_on_create(admin_client, project, asset, moment, kind):
    """#879: refused under ``name``, and nothing of the second render is left."""
    assert create(admin_client, kind, project, asset, 'Twice879').status_code == 201
    jobs = Job.objects.count()
    assert_taken(create(admin_client, kind, project, asset, 'Twice879'), kind)
    assert (KINDS[kind][2].objects.filter(name='Twice879').count(), Job.objects.count()) == (1, jobs)


@pytest.mark.django_db(transaction=True)
def test_a_taken_name_without_an_open_transaction(admin_client, project, asset, check_sees_nothing):
    """#879: a single Blender job opens no transaction; a taken name is the 400 under ``name`` there too."""
    assert create(admin_client, 'job', project, asset, 'Alone879').status_code == 201
    assert_taken(create(admin_client, 'job', project, asset, 'Alone879'), 'job')
    assert Job.objects.filter(name='Alone879').count() == 1


def test_another_refusal_of_the_database_is_not_a_taken_name():
    """#879: only a name that really is taken becomes the 400."""
    with pytest.raises(IntegrityError):
        name_checks.raise_if_name_taken(IntegrityError('other'), Job, Job.objects.none())


@EACH
def test_a_taken_name_on_rename(admin_client, project, asset, update_moment, kind):
    """#879: the row keeps its name; its own name may be sent back."""
    create(admin_client, kind, project, asset, 'First879')
    url = f"{KINDS[kind][0]}{create(admin_client, kind, project, asset, 'Second879').data['id']}/"
    assert_taken(admin_client.patch(url, {'name': 'First879'}, format='json'), kind)
    assert admin_client.get(url).data['name'] == 'Second879'
    assert admin_client.patch(url, {'name': 'Second879'}, format='json').status_code == 200


def test_a_job_moved_to_a_scene_that_has_its_name(admin_client, project, asset, update_moment):
    """#879: a job name is unique per scene, so another scene may have it, until the job moves there."""
    other = Asset.objects.create(project=project, name='Other879', scene_sha256=asset.scene_sha256,
                                 scene_kind=asset.scene_kind, scene_status=asset.scene_status)
    create(admin_client, 'job', project, asset, 'Moving879')
    second = create(admin_client, 'job', project, other, 'Moving879')
    assert second.status_code == 201, second.data
    assert_taken(admin_client.patch(f"{JOBS}{second.data['id']}/", {'asset_id': asset.pk}, format='json'), 'job')


@pytest.mark.parametrize('kind, child', [('animation', 'Clash879_Frame_0001'), ('tiled job', 'Clash879_Tile_0_1')])
def test_a_built_name_another_job_has(admin_client, project, asset, kind, child):
    """#879: a single job named like a frame or tile; the reason names it, and nothing of the render is left."""
    create(admin_client, 'job', project, asset, child)
    answer = create(admin_client, kind, project, asset, 'Clash879')
    assert (answer.status_code, list(answer.data)) == (400, ['name'])
    assert f"'{child}'" in answer.data['name'][0]
    assert (KINDS[kind][2].objects.count(), Job.objects.count()) == (0, 1)


@pytest.mark.parametrize('kind', ['animation', 'tiled job'])
def test_the_former_name_of_a_renamed_render(admin_client, project, asset, kind):
    """#879: its jobs keep their old names, so the old name stays taken for this scene: 400, not a 500."""
    first = create(admin_client, kind, project, asset, 'Former879')
    admin_client.patch(f"{KINDS[kind][0]}{first.data['id']}/", {'name': 'Later879'}, format='json')
    answer = create(admin_client, kind, project, asset, 'Former879')
    assert (answer.status_code, list(answer.data)) == (400, ['name'])
