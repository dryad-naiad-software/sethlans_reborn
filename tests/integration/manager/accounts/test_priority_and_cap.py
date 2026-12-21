# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-DO-3 (a user sends Low or Normal only) and UR-DO-5 (one request makes at most 100,000 jobs)."""
import pytest

from workers.job_cap import MAX_JOBS_PER_REQUEST
from workers.models import Account, Animation, Job, SequenceSubmission, TiledJob

from ..sequence.sequence_helpers import DISCOVERIES, discovery_body
from ..sequence.submission_helpers import submission_body

pytestmark = pytest.mark.django_db
JOB = {'name': 'PJob', 'output_file_pattern': '//o/f_####.png', 'start_frame': 1, 'end_frame': 1}
ANIMATION = {'name': 'PAnim', 'output_file_pattern': '//o/f_####.png', 'start_frame': 1, 'end_frame': 2, 'frame_step': 1}
TILED = {'name': 'PTiled', 'final_resolution_x': 640, 'final_resolution_y': 480, 'tile_count_x': 2, 'tile_count_y': 2}
CREATES = {'job': ('/api/jobs/', JOB, False), 'animation': ('/api/animations/', ANIMATION, True),
           'tiled job': ('/api/tiled-jobs/', TILED, True)}
PRIORITY_OF = {'job': Job, 'animation': Animation, 'tiled job': TiledJob}
URL_OF = {'job': 'jobs/{job}', 'animation': 'animations/{animation}', 'tiled job': 'tiled-jobs/{tiled}'}


def _body(world, template, with_project):
    own = {'asset_id': world.ann_rows.asset.pk}
    return {**template, **own, **({'project': world.ann_rows.project.pk} if with_project else {})}


@pytest.mark.parametrize('kind', CREATES)
@pytest.mark.parametrize('priority, status', [(0, 201), (1, 201), (2, 400), (3, 400)])
def test_a_user_creates_at_low_or_normal_only(world, kind, priority, status):
    """UR-DO-3: High and Urgent are 400 under ``priority`` on create; an admin sets any."""
    url, template, with_project = CREATES[kind]
    response = world.ann.post(url, {**_body(world, template, with_project), 'priority': priority}, format='json')
    assert response.status_code == status, response.content
    if status == 400:
        assert 'priority' in response.json()


@pytest.mark.parametrize('kind', CREATES)
def test_an_admin_creates_at_any_priority(world, kind):
    """UR-DO-3: only a user is held to Low and Normal."""
    url, template, with_project = CREATES[kind]
    response = world.admin.post(url, {**_body(world, template, with_project), 'priority': 3}, format='json')
    assert response.status_code == 201, response.content
    assert response.json()['priority'] == 3


def test_a_user_submits_a_version_at_low_or_normal_only(world, unreal_scene):
    """UR-DO-3: the sequence create takes the same rule."""
    _world, submission, _piece, _blender = unreal_scene
    Account.objects.filter(user=world.users['ann']).update(may_send_unreal=True)
    body = submission_body(submission.asset)
    refused = world.ann.post('/api/sequence-submissions/', {**body, 'priority': 2}, format='json')
    assert refused.status_code == 400 and 'priority' in refused.json(), refused.content


@pytest.mark.parametrize('kind', CREATES)
def test_a_user_moves_their_own_work_between_low_and_normal(world, kind):
    """UR-DO-3: 200 for 0 and 1; a value above Normal is 400 and changes nothing."""
    row = {'job': world.ann_rows.job, 'animation': world.ann_rows.animation, 'tiled job': world.ann_rows.tiled}[kind]
    url = '/api/' + URL_OF[kind].format(job=row.pk, animation=row.pk, tiled=row.pk) + '/priority/'
    for priority in (0, 1):
        assert world.ann.post(url, {'priority': priority}, format='json').status_code == 200
        assert PRIORITY_OF[kind].objects.get(pk=row.pk).priority == priority
    assert world.ann.post(url, {'priority': 2}, format='json').status_code == 400
    assert PRIORITY_OF[kind].objects.get(pk=row.pk).priority == 1


@pytest.mark.parametrize('kind', CREATES)
def test_work_at_high_or_urgent_is_403_for_a_user_and_nothing_is_written(world, kind):
    """UR-DO-3: decided from the locked rows: the parent and its jobs keep their priority; an admin may change it."""
    row = {'job': world.ann_rows.job, 'animation': world.ann_rows.animation, 'tiled job': world.ann_rows.tiled}[kind]
    model = PRIORITY_OF[kind]
    model.objects.filter(pk=row.pk).update(priority=3)
    Job.objects.filter(asset=world.ann_rows.asset).update(priority=3)
    before = list(Job.objects.order_by('pk').values_list('pk', 'priority'))
    url = '/api/' + URL_OF[kind].format(job=row.pk, animation=row.pk, tiled=row.pk) + '/priority/'
    response = world.ann.post(url, {'priority': 0}, format='json')
    assert response.status_code == 403 and response.json()['code'] == 'priority_admin_only', response.content
    assert model.objects.get(pk=row.pk).priority == 3
    assert list(Job.objects.order_by('pk').values_list('pk', 'priority')) == before
    assert world.admin.post(url, {'priority': 0}, format='json').status_code == 200


def test_a_user_with_the_tick_cannot_move_a_version_at_high(world, unreal_scene):
    """UR-DO-3: the same 403 on a sequence version."""
    _world, submission, _piece, _blender = unreal_scene
    Account.objects.filter(user=world.users['ann']).update(may_send_unreal=True)
    SequenceSubmission.objects.filter(pk=submission.pk).update(priority=2)
    response = world.ann.post(f'/api/sequence-submissions/{submission.pk}/priority/', {'priority': 0}, format='json')
    assert response.status_code == 403 and response.json()['code'] == 'priority_admin_only'
    assert SequenceSubmission.objects.get(pk=submission.pk).priority == 2


def _animation(world, **fields):
    return {**_body(world, ANIMATION, True), **fields}


@pytest.mark.parametrize('who', ['ann', 'admin'])
def test_one_request_makes_at_most_the_cap_in_jobs_for_everyone(world, who):
    """UR-DO-5: frames times tiles over 100,000 is 400, naming the limit; nothing is created."""
    client = getattr(world, who)
    count = Job.objects.count(), Animation.objects.count()
    over = _animation(world, end_frame=MAX_JOBS_PER_REQUEST + 1)
    response = client.post('/api/animations/', over, format='json')
    assert response.status_code == 400 and '100,000' in response.content.decode(), response.content
    tiled = _animation(world, end_frame=25_001, tiling_config='2x2',
                       render_settings={'render.resolution_x': 640, 'render.resolution_y': 480})
    response = client.post('/api/animations/', tiled, format='json')
    assert response.status_code == 400 and '100,000' in response.content.decode(), response.content
    assert (Job.objects.count(), Animation.objects.count()) == count


def test_a_tiled_job_over_the_cap_is_400(world):
    """UR-DO-5: the tile grid counts."""
    body = _body(world, {**TILED, 'tile_count_x': 400, 'tile_count_y': 400}, True)
    response = world.ann.post('/api/tiled-jobs/', body, format='json')
    assert response.status_code == 400 and '100,000' in response.content.decode(), response.content
    assert TiledJob.objects.filter(name='PTiled').count() == 0


def _discover(client, asset, sequence):
    return client.post(DISCOVERIES, discovery_body(asset, sequence=sequence), format='json')


def test_a_person_has_one_open_shot_reading_at_a_time(unreal_scene):
    """UR-DO-3: the shots job is URGENT, so a second new one is 409 until the first is done; reuse and admins are free."""
    world, _submission, piece, _blender = unreal_scene
    asset = piece.asset
    Account.objects.filter(user=world.users['ann']).update(may_send_unreal=True)
    first = _discover(world.ann, asset, '/Game/Cinematics/A.A')
    assert first.status_code == 201
    busy = _discover(world.ann, asset, '/Game/Cinematics/B.B')
    assert (busy.status_code, busy.json()['code']) == (409, 'discovery_busy')
    assert _discover(world.ann, asset, '/Game/Cinematics/A.A').status_code == 200  # the same key is reused
    assert _discover(world.admin, asset, '/Game/Cinematics/B.B').status_code == 201
    assert _discover(world.admin, asset, '/Game/Cinematics/C.C').status_code == 201
    Job.objects.filter(unreal_kind='shots').update(status='DONE')  # the admin's are on Ann's project too
    assert _discover(world.ann, asset, '/Game/Cinematics/D.D').status_code == 201
