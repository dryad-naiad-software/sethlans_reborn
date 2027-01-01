# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for ``running_jobs`` of the worker list: what each machine renders now, and for which project (#868).
"""

from collections import Counter
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator

from tests.unit.manager.card_report_helpers import KEY, KEY_2, card, stored
from workers.models import Worker
from workers.services.claim_device import device_of_claim

from .accounts.helpers import client_token_client, make_project, make_user, sign_in
from .estimate_helpers import add_pieces, animation, done, plain_asset, rendering, tiled_job, waiting
from .unreal_helpers import BUILD, unreal_asset, unreal_project

pytestmark = pytest.mark.django_db

HEARTBEAT = '/api/heartbeat/'
MEDIA = 'http://testserver/media/'


def _row(client, worker):
    return next(row for row in client.get(HEARTBEAT).json() if row['id'] == worker.pk)


def _entry(job, percent=None, is_render=True, piece=None, thumbnail=None, card_keys=None):
    project = job.asset.project
    return {'id': job.pk, 'project_id': str(project.pk), 'project_name': project.name,
            'estimated_percent': percent, 'is_render': is_render,
            'piece': piece, 'thumbnail': thumbnail, 'card_keys': card_keys}


@pytest.mark.usefixtures('fixed_clock')
def test_each_machine_lists_its_own_running_jobs(admin_client, worker_with_token, make_worker_client, asset):
    """#868: two jobs of one project by id, the other machine's job, and nothing for a machine that has only finished."""
    worker, _client = worker_with_token
    other, _client, _token = make_worker_client('other-host')
    free, _client, _token = make_worker_client('free-host')
    scene = plain_asset(make_project(None, name='OtherProject'))
    row = animation(asset, done(1000, assigned_worker=free), rendering(500, assigned_worker=worker), *waiting(1))
    single, = add_pieces(asset, [rendering(500, assigned_worker=worker)])
    theirs, = add_pieces(scene, [rendering(500, assigned_worker=other)])

    assert _row(admin_client, worker)['running_jobs'] == [
        _entry(row.jobs.get(status='RENDERING'), 50, piece='Frame 1'), _entry(single)]
    assert _row(admin_client, other)['running_jobs'] == [_entry(theirs)]
    assert _row(admin_client, free)['running_jobs'] == []


def test_the_piece_and_the_picture_of_a_blender_render(admin_client, worker_with_token, asset):
    """#878: the plain name of the piece; the render's own picture, else its newest finished frame, never a tile."""
    worker, _client = worker_with_token
    mine = {'assigned_worker': worker}
    frames = animation(asset, done(5, 90, thumbnail='old.png'), done(5, 10, thumbnail='new.png'),
                       rendering(5, start_frame=155, end_frame=155, **mine), name='Frames')
    grid = animation(asset, name='Grid', tiling_config='2x2')
    frame = grid.frames.create(frame_number=12)
    add_pieces(asset, [done(5, thumbnail='tile.png', animation_frame=frame), rendering(
        5, name='Grid_Frame_0012_Tile_1_2', start_frame=12, end_frame=12, animation_frame=frame, **mine)], animation=grid)
    tiles = tiled_job(asset, rendering(5, name='Tiles_Tile_0_1', **mine))
    add_pieces(asset, [rendering(5, **mine)])  # an image of its own

    def shown():
        return [(job['piece'], job['thumbnail']) for job in _row(admin_client, worker)['running_jobs']]
    names = ['Frame 155', 'Frame 12, tile 1, 2', 'Tile 0, 1', None]
    assert shown() == list(zip(names, [f'{MEDIA}new.png', None, None, None]))
    for row in (frames, grid, tiles):
        type(row).objects.filter(pk=row.pk).update(thumbnail=f'{row.name}.png')
    assert shown() == list(zip(names, [f'{MEDIA}Frames.png', f'{MEDIA}Grid.png', f'{MEDIA}EstimateTiles.png', None]))


@pytest.mark.parametrize('cards', [{}, stored(cards=[card()])], ids=['no-card-report', 'on-the-processor'])
def test_a_render_that_is_on_no_card(admin_client, worker_with_token, asset, cards):
    """#868: a machine without a card report, or with a free card while its processor renders, names its job too."""
    worker, _client = worker_with_token
    Worker.objects.filter(pk=worker.pk).update(card_status=cards)
    job, = add_pieces(asset, [rendering(500, assigned_worker=worker, render_device='CPU')])
    row = _row(admin_client, worker)
    assert row['running_jobs'] == [_entry(job)]
    assert row['card_status'] == (cards or None)


@pytest.mark.parametrize('kind, is_render, piece', [
    ('render', True, None), ('pilot', False, 'Memory test'), ('audio', False, 'Sound'), ('shots', False, 'Reading the shots')])
def test_unreal_work_that_is_no_render(admin_client, worker_with_token, kind, is_render, piece):
    """#868, #878: a memory test, a sound job and a shot discovery are listed, marked as no render and named."""
    worker, _client = worker_with_token
    job, = add_pieces(unreal_asset(project=unreal_project(name='ShowOne')), [rendering(
        500, assigned_worker=worker, renderer='UNREAL', engine_build=BUILD, unreal_kind=kind)])
    assert _row(admin_client, worker)['running_jobs'] == [_entry(job, is_render=is_render, piece=piece)]


def test_each_job_names_its_card_for_an_admin_only(admin_client, worker_with_token):
    """#916: two equal cards told apart by key, as the machine's card list has it; a person gets no key anywhere."""
    worker, _client = worker_with_token
    ann = make_user('ann')
    scene = plain_asset(make_project(ann))
    Worker.objects.filter(pk=worker.pk).update(card_status=stored(cards=[card(key=KEY), card(key=KEY_2)]))
    worker.refresh_from_db()

    def job(*keys, kind='gpu', **fields):
        device = device_of_claim(worker, {'kind': kind, 'card_keys': list(keys)}, 1)
        return rendering(5, assigned_worker=worker, claim_device=device, **fields)
    jobs = add_pieces(scene, [
        job(KEY_2), job(KEY), job(KEY, KEY_2), job(kind='cpu'), job(KEY, render_engine='BLENDER_EEVEE_NEXT'),
        rendering(5, assigned_worker=worker)])
    row = _row(admin_client, worker)
    assert [shown['card_keys'] for shown in row['running_jobs']] == [[KEY_2], [KEY], [KEY, KEY_2], [], None, None]
    assert {KEY, KEY_2} == {item['key'] for item in row['card_status']['cards']}
    person = sign_in(ann)
    assert person.get(HEARTBEAT).status_code == 403
    for url in ('/api/jobs/', f'/api/jobs/{jobs[0].pk}/', f'/api/projects/{scene.project_id}/renders/',
                '/api/projects/', '/api/farm-summary/'):
        answer = person.get(url)
        assert answer.status_code == 200 and b'pci:' not in answer.content and b'card_keys' not in answer.content


def test_the_jobs_are_in_the_order_of_their_claims(admin_client, worker_with_token, asset):
    """#916: the last one is the newest claim, not the highest id; one without a start counts as the oldest."""
    worker, _client = worker_with_token
    again, first, bare = add_pieces(asset, [
        rendering(5, assigned_worker=worker), rendering(50, assigned_worker=worker),
        {**rendering(0, assigned_worker=worker), 'started_at': None}])
    assert [job['id'] for job in _row(admin_client, worker)['running_jobs']] == [bare.pk, first.pk, again.pk]


def test_an_offline_machine_keeps_its_job(admin_client, worker_with_token, asset):
    """#868: until the job is given back it is still that machine's."""
    worker, _client = worker_with_token
    Worker.objects.filter(pk=worker.pk).update(last_seen=timezone.now() - timedelta(days=1), status='RENDERING')
    job, = add_pieces(asset, [rendering(500, assigned_worker=worker)])
    row = _row(admin_client, worker)
    assert (row['status'], row['running_jobs']) == ('OFFLINE', [_entry(job)])


def test_only_an_admin_gets_the_list(admin_client, worker_with_token, asset):
    """#868: not the worker's own heartbeat answer, nor a worker, a person or a connected editor asking for the list."""
    worker, client = worker_with_token
    add_pieces(asset, [rendering(500, assigned_worker=worker)])
    for body in ({}, {'os': 'Linux'}):
        answer = client.post(HEARTBEAT, {'hostname': worker.hostname, **body}, format='json')
        assert answer.status_code == 200 and 'running_jobs' not in answer.data
    person = make_user('ann', may_send_unreal=True)
    for caller in (client, sign_in(person), *(client_token_client(person, kind) for kind in ('blender', 'unreal'))):
        assert caller.get(HEARTBEAT).status_code in (401, 403)


def test_another_answer_about_a_machine_does_not_tell(admin_client, worker_with_token, asset):
    """#868: null, not an empty list: a rename does not say that nothing runs."""
    worker, _client = worker_with_token
    add_pieces(asset, [rendering(500, assigned_worker=worker)])
    answer = admin_client.post(f'{HEARTBEAT}{worker.uuid}/rename/', {'name': 'new-name'}, format='json')
    assert answer.status_code == 200 and answer.data['running_jobs'] is None


def test_the_schema_describes_the_list_and_keeps_it_out_of_the_heartbeat_answer():
    """#868: every field of an entry is documented and always there."""
    schemas = SchemaGenerator().get_schema(request=None, public=True)['components']['schemas']
    fields = {'id', 'project_id', 'project_name', 'estimated_percent', 'is_render', 'piece', 'thumbnail', 'card_keys'}
    entry = schemas['WorkerRunningJob']
    assert set(entry['properties']) == set(entry['required']) == fields
    assert schemas['Worker']['properties']['running_jobs']['items'] == {'$ref': '#/components/schemas/WorkerRunningJob'}
    assert 'running_jobs' not in schemas['WorkerHeartbeatResponse']['properties']
    assert 'project_name' not in schemas['WorkerCard']['properties']


@pytest.mark.usefixtures('fixed_clock')
def test_the_worker_list_costs_the_same_for_one_and_twenty(admin_client, make_worker_client):
    """#857, #868, #878: twenty machines of two cards each, every one in its own project, cost the queries of one."""
    counts = []
    for upto in (1, 20):
        for number in range(1 if upto == 20 else 0, upto):
            worker, _client, _token = make_worker_client(f'host-{number}')
            scene = plain_asset(make_project(None, name=f'Project{number:02}'))
            row = animation(scene, done(1000, thumbnail='done.png'), *[rendering(500, assigned_worker=worker)] * 2)
            tiled_job(scene, rendering(500, assigned_worker=worker, name=f'Tiles{number:02}_Tile_0_1'),
                      name=f'Tiles{number:02}')
            cards = [card(key=key, job_id=job.pk, renderer='BLENDER')
                     for key, job in zip((KEY, KEY_2), row.jobs.filter(status='RENDERING'))]
            Worker.objects.filter(pk=worker.pk).update(card_status=stored(cards=cards))
        admin_client.get(HEARTBEAT)
        with CaptureQueriesContext(connection) as queries:
            rows = admin_client.get(HEARTBEAT).data
        # A tile has no finished tile beside it: no picture and no percentage.
        assert {job['thumbnail'] for row in rows for job in row['running_jobs']} == {f'{MEDIA}done.png', None}
        jobs = Counter((job['project_name'], job['estimated_percent']) for row in rows for job in row['running_jobs'])
        assert jobs == {(f'Project{number:02}', percent): count
                        for number in range(upto) for percent, count in ((50, 2), (None, 1))}
        assert {item['estimated_percent'] for row in rows for item in row['card_status']['cards']} == {50}
        counts.append(len(queries))
    assert counts[0] == counts[1]
