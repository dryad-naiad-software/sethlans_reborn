# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the single frames and tiles of a render (#875): pages, names, failures, scope and cost."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from drf_spectacular.generators import SchemaGenerator

from workers.models import Job, JobFailure, JobStatus, Project, QueueSetting
from workers.models.job_failures import FailureKind

from .accounts.helpers import client_token_client, make_project, make_user, sign_in
from .estimate_helpers import add_pieces, animation, done, plain_asset, rendering, tiled_job, waiting
from .render_action_helpers import listed
from .test_project_cards import PROJECTS, put, single

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]
MEDIA = 'http://testserver/media/'
FAILED = {'status': JobStatus.ERROR, 'error_message': 'No camera.'}
JOIN_ERROR = 'Frame assembly failed: The image of tile 0, 1 is missing.'


def _url(asset, kind, row, query=''):
    return f'{PROJECTS}{asset.project_id}/renders/{kind}/{row.pk}/pieces/{query}'


def _pieces(client, asset, kind, row, query=''):
    answer = client.get(_url(asset, kind, row, query))
    assert answer.status_code == 200, answer.data
    return answer.data


def _names(shown):
    return [piece['name'] for piece in shown['results']]


def _frames(asset, *pieces, **fields):
    """An animation whose frames 1, 2, ... are ``pieces``."""
    return animation(asset, *({**piece, 'start_frame': number, 'end_frame': number}
                              for number, piece in enumerate(pieces, 1)), **fields)


def _grid(asset, row, number, *tiles, status='PENDING', error=''):
    """Frame ``number`` of an animation in 2x2 tiles, with the jobs the manager would make."""
    frame = row.frames.create(frame_number=number, status=status, error_message=error)
    add_pieces(asset, [
        {**tile, 'name': f'{row.name}_Frame_{number:04d}_Tile_{place // 2}_{place % 2}', 'animation_frame': frame,
         'start_frame': number, 'end_frame': number} for place, tile in enumerate(tiles)], animation=row)
    return frame


def test_everything_about_a_frame(admin_client, asset, worker_with_token):
    """#875: a finished, a running, a failed, a waiting and a paused frame, each with what its row shows."""
    worker, _client = worker_with_token
    row = _frames(
        asset, done(5, render_time_seconds=5, output_file='f1.png', thumbnail='small.png', assigned_worker=worker),
        rendering(5, assigned_worker=worker), {**FAILED, 'render_time_seconds': 9},
        {'render_time_seconds': 7, 'error_message': 'Failed on 1 machine: x'}, {'is_paused': True})
    put(row, 'RENDERING')
    ids = list(Job.objects.filter(animation=row).order_by('start_frame').values_list('pk', flat=True))
    empty = {'thumbnail': None, 'image': None, 'render_time_seconds': None, 'attempt_note': None, 'reason': None,
             'machine': None, 'rendered_on': None, 'rendered_on_unknown': None}
    assert _pieces(admin_client, asset, 'animation', row) == {'count': 5, 'results': [
        {**empty, 'id': str(ids[0]), 'job': ids[0], 'name': 'Frame 1', 'state': 'done', 'image': f'{MEDIA}f1.png',
         'thumbnail': f'{MEDIA}small.png', 'render_time_seconds': 5, 'machine': worker.name,
         'rendered_on_unknown': 'not_recorded', 'actions': []},
        {**empty, 'id': str(ids[1]), 'job': ids[1], 'name': 'Frame 2', 'state': 'rendering', 'machine': worker.name,
         'rendered_on_unknown': 'not_recorded', 'actions': ['cancel']},
        {**empty, 'id': str(ids[2]), 'job': ids[2], 'name': 'Frame 3', 'state': 'failed', 'reason': 'No camera.',
         'actions': ['retry']},
        {**empty, 'id': str(ids[3]), 'job': ids[3], 'name': 'Frame 4', 'state': 'waiting', 'actions': ['cancel']},
        {**empty, 'id': str(ids[4]), 'job': ids[4], 'name': 'Frame 5', 'state': 'paused', 'actions': ['cancel']},
    ]}


@pytest.mark.parametrize('paused', ['project', 'queue'])
def test_a_pause_holds_the_waiting_pieces(admin_client, asset, paused):
    """#875: as the render itself says; a running piece goes on."""
    row = put(_frames(asset, rendering(5), *waiting()), 'RENDERING')
    if paused == 'project':
        Project.objects.filter(pk=asset.project_id).update(is_paused=True)
    else:
        QueueSetting.objects.update_or_create(pk=1, defaults={'queue_paused': True})
    assert [piece['state'] for piece in _pieces(admin_client, asset, 'animation', row)['results']] == [
        'rendering', 'paused']


def test_the_actions_are_what_the_job_routes_accept(admin_client, asset):
    """#875: every offered action is accepted, every other one refused, for each state of a frame."""
    row = put(_frames(asset, done(5), rendering(5), FAILED, *waiting(), {'status': JobStatus.CANCELED}), 'RENDERING')
    routes = {'cancel': 'cancel', 'retry': 'requeue'}
    for piece in _pieces(admin_client, asset, 'animation', row)['results']:
        for action, route in routes.items():
            before = Job.objects.filter(pk=piece['job'])
            status = before.values_list('status', flat=True).get()
            answer = admin_client.post(f"/api/jobs/{piece['job']}/{route}/")
            assert (answer.status_code == 200) == (action in piece['actions']), (piece['name'], action)
            before.update(status=status)


def test_the_tiles_of_an_image(admin_client, asset):
    """#875: "Tile row, column" as in the name of the job, in the order of the places."""
    row = tiled_job(asset, name='Close-up, 8K')
    add_pieces(asset, [{**(FAILED if place == 2 else {}), 'name': f'{row.name}_Tile_{place // 2}_{place % 2}'}
                       for place in range(4)], tiled_job=row)
    assert _names(_pieces(admin_client, asset, 'tiled', row)) == ['Tile 0, 0', 'Tile 0, 1', 'Tile 1, 0', 'Tile 1, 1']
    failed = _pieces(admin_client, asset, 'tiled', row, '?state=failed')
    assert (failed['count'], _names(failed), failed['results'][0]['reason']) == (1, ['Tile 1, 0'], 'No camera.')


def test_the_pages(admin_client, asset):
    """#875: 25 at a time in frame order, whatever the order they were made in; a wrong query is 400."""
    row = animation(asset, *({'start_frame': number, 'end_frame': number} for number in range(60, 0, -1)))
    first = _pieces(admin_client, asset, 'animation', row)
    assert (first['count'], _names(first)) == (60, [f'Frame {number}' for number in range(1, 26)])
    assert _names(_pieces(admin_client, asset, 'animation', row, '?limit=2&offset=58')) == ['Frame 59', 'Frame 60']
    assert _pieces(admin_client, asset, 'animation', row, '?offset=60') == {'count': 60, 'results': []}
    for wrong in ('limit=0', 'limit=101', 'offset=-1', 'offset=x', 'state=done'):
        assert admin_client.get(_url(asset, 'animation', row, f'?{wrong}')).status_code == 400, wrong


def test_a_frame_that_only_failed_in_joining_is_found(admin_client, asset):
    """#875: it has no failed tile, so it stands in the list itself, before its tiles, across the pages too."""
    row = put(animation(asset, name='Grid', tiling_config='2x2'), 'RENDERING', end_frame=4)
    _grid(asset, row, 1, *[done(5)] * 4, status='DONE')
    whole = _grid(asset, row, 2, *[done(5)] * 4, status='ERROR', error=JOIN_ERROR)
    _grid(asset, row, 3, done(5), FAILED, done(5), done(5), status='ERROR', error='1 of 4 tiles did not complete.')
    failed = _pieces(admin_client, asset, 'animation', row, '?state=failed')
    assert (failed['count'], _names(failed)) == (2, ['Frame 2', 'Frame 3, tile 0, 1'])
    assert failed['results'][0] == {
        'id': f'frame-{whole.pk}', 'job': None, 'name': 'Frame 2', 'state': 'failed', 'thumbnail': None, 'image': None,
        'render_time_seconds': None, 'attempt_note': None, 'reason': JOIN_ERROR, 'machine': None,
        'rendered_on': None, 'rendered_on_unknown': None, 'actions': []}
    everything = _names(_pieces(admin_client, asset, 'animation', row))
    assert everything[3:7] == ['Frame 1, tile 1, 1', 'Frame 2', 'Frame 2, tile 0, 0', 'Frame 2, tile 0, 1']
    paged = [_pieces(admin_client, asset, 'animation', row, f'?limit=5&offset={offset}') for offset in (0, 5, 10)]
    assert ([page['count'] for page in paged], sum(map(_names, paged), [])) == ([13] * 3, everything)


def test_who_sees_what(admin_client, worker_with_token):
    """#875: the owner without machine names; somebody else 404; a worker and a connected computer 403."""
    ann, bob = make_user('ann'), make_user('bob')
    asset = plain_asset(make_project(ann))
    worker, worker_client = worker_with_token
    row = _frames(asset, rendering(5, assigned_worker=worker), {**FAILED, 'assigned_worker': worker}, *waiting())
    running, failed, _waits = Job.objects.filter(animation=row).order_by('start_frame')
    for job, name in ((running, 'Bench A'), (running, 'Bench B'), (failed, 'Bench A')):
        JobFailure.objects.create(job=job, worker_name=name)
    JobFailure.objects.create(job=running, worker_name='Bench C', kind=FailureKind.REFUSED)  # no try, no note

    def notes(client):
        return [(piece['attempt_note'], piece['machine']) for piece in _pieces(client, asset, 'animation', row)['results']]
    assert notes(admin_client) == [
        ('Failed on Bench A and Bench B. Retry 2 of 2', worker.name), ('Failed on Bench A', worker.name), (None, None)]
    assert notes(sign_in(ann)) == [('Retry 2 of 2', None), (None, None), (None, None)]
    url = _url(asset, 'animation', row)
    assert sign_in(bob).get(url).status_code == 404
    assert worker_client.get(url).status_code == client_token_client(ann, 'blender').get(url).status_code == 403


def test_renders_without_such_a_list(admin_client, asset):
    """#875: 404 for a single image, a sequence, another project's render, an unknown id."""
    other = plain_asset(Project.objects.create(name='Other', blender_version=asset.project.blender_version))
    image, elsewhere = single(asset, 'QUEUED'), animation(other, *waiting())
    base = f'{PROJECTS}{asset.project_id}/renders/'
    for rest in (f'single/{image.pk}', 'sequence/1', f'animation/{elsewhere.pk}', 'animation/abc', 'tiled/123'):
        assert admin_client.get(f'{base}{rest}/pieces/').status_code == 404, rest


def test_the_first_failure_while_it_still_renders(admin_client, asset):
    """#875: which piece failed first and why; once the render has ended ``reason`` says it."""
    late = {**FAILED, 'error_message': ' x' * 2000}
    put(_frames(asset, done(5), {'status': JobStatus.ERROR}, FAILED, late, *waiting(), name='Film'), 'RENDERING')
    put(_frames(asset, rendering(5), late, name='LongText'), 'RENDERING')
    put(_frames(asset, rendering(5), done(5), name='Fine'), 'RENDERING')
    put(_frames(asset, FAILED, name='Over'), 'ERROR', ended=5, error_message='1 of 1 frames did not complete.')
    grid = put(animation(asset, name='Grid', tiling_config='2x2'), 'RENDERING', end_frame=4)
    _grid(asset, grid, 1, *[done(5)] * 4, status='ERROR', error=JOIN_ERROR)
    _grid(asset, grid, 2, FAILED, rendering(5), *waiting(2))
    tiles = put(tiled_job(asset, name='Tiles'), 'RENDERING')
    add_pieces(asset, [{**FAILED, 'name': 'Tiles_Tile_1_2'}, rendering(5)], tiled_job=tiles)
    shown = {name: listed(admin_client, asset.project_id, name) for name in (
        'Film', 'LongText', 'Fine', 'Over', 'Grid', 'Tiles')}
    assert shown['LongText'].pop('first_failure').endswith('x...')
    assert {name: row.get('first_failure') for name, row in shown.items()} == {
        'Film': 'Frame 3: No camera.', 'LongText': None, 'Fine': None, 'Over': None, 'Grid': f'Frame 1: {JOIN_ERROR}',
        'Tiles': 'Tile 1, 2: No camera.'}
    assert {name: row['reason'] for name, row in shown.items() if row['reason']} == {
        'Over': '1 of 1 frames did not complete.'}
    grid.frames.all().update(error_message='', status='PENDING')
    assert listed(admin_client, asset.project_id, 'Grid')['first_failure'] == 'Frame 2, tile 0, 0: No camera.'


def test_the_cost(admin_client, asset):
    """#875: the queries do not grow with the frames, no list of all of them is read, and nothing is written."""
    counts = []
    for number in (2, 40):
        row = put(animation(asset, name=f'Grid{number}', tiling_config='2x2'), 'RENDERING', end_frame=number)
        for frame in range(1, number + 1):
            _grid(asset, row, frame, *[done(5)] * 4, status='ERROR', error=JOIN_ERROR)
        with CaptureQueriesContext(connection) as queries:
            shown = _pieces(admin_client, asset, 'animation', row, '?limit=7')
        assert (shown['count'], len(shown['results'])) == (5 * number, 7)
        assert not [query for query in queries if query['sql'].startswith(('INSERT', 'UPDATE', 'DELETE'))]
        assert sum('LIMIT 7' in query['sql'] for query in queries) == 1
        counts.append(len(queries))
    assert counts[0] == counts[1]


def test_the_schema():
    """#875: every field is described, and only the kinds with pieces are offered."""
    parts = SchemaGenerator().get_schema(request=None, public=True)
    for name in ('RenderPiece', 'RenderPieces'):
        fields = parts['components']['schemas'][name]['properties'].values()
        assert all(field.get('description') for field in fields), name
    route = parts['paths']['/api/projects/{id}/renders/{kind}/{render_id}/pieces/']['get']
    given = {item['name']: item['schema'] for item in route['parameters']}
    assert set(given) == {'id', 'kind', 'render_id', 'limit', 'offset', 'state'}
    assert (set(given['kind']['enum']), given['state']['enum']) == ({'animation', 'tiled'}, ['failed'])
