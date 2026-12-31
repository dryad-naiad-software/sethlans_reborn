# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the list of a project's renders (#867): order, fields, scope and cost."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from drf_spectacular.generators import SchemaGenerator

from workers.models import Animation, AnimationVideo, Asset, Job, JobStatus, TiledJob

from .accounts.helpers import client_token_client, make_project, make_user, sign_in
from .estimate_helpers import add_pieces, animation, done, plain_asset, rendering, tiled_job, waiting
from .render_action_helpers import listed
from .test_project_cards import PROJECTS, put, single

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]


def _renders(client, asset, query=''):
    answer = client.get(f'{PROJECTS}{asset.project_id}/renders/{query}')
    assert answer.status_code == 200, answer.data
    return answer.data


def test_the_current_render_first_then_the_newest(admin_client, asset):
    """#867: the card's render leads whatever its age; the limit keeps it, and ``count`` counts all."""
    put(animation(asset, rendering(5), name='Runs'), 'RENDERING', submitted=9000)
    put(tiled_job(asset, *waiting(4), name='Tiles'), 'QUEUED', submitted=20)
    single(asset, 'DONE', submitted=10, ended=1, name='Image')
    put(animation(asset, done(5), name='Oldest'), 'DONE', submitted=9500, ended=9000)
    shown = _renders(admin_client, asset)
    assert (shown['count'], [row['name'] for row in shown['results']]) == (4, ['Runs', 'Image', 'Tiles', 'Oldest'])
    assert [row['name'] for row in _renders(admin_client, asset, '?limit=2')['results']] == ['Runs', 'Image']
    card = admin_client.get(f'{PROJECTS}{asset.project_id}/').data['current_render']
    assert card['state'] == 'rendering' and card['id'] == shown['results'][0]['id']
    assert {name: shown['results'][0][name] for name in card if name != 'thumbnail'} == {
        name: value for name, value in card.items() if name != 'thumbnail'}
    for limit in ('0', '1001', 'x'):
        assert admin_client.get(f'{PROJECTS}{asset.project_id}/renders/?limit={limit}').status_code == 400


def test_a_project_without_renders(admin_client, asset):
    """#867: an empty list."""
    assert _renders(admin_client, asset) == {'count': 0, 'results': []}


def test_the_fields_of_an_animation(admin_client, asset, worker_with_token, make_worker_client):
    """#867: times, size of the scene, machines by name, and the project's other pictures are not borrowed."""
    worker, (other, *_) = worker_with_token[0], make_worker_client('other-host')
    Asset.objects.filter(pk=asset.pk).update(
        scene_info={'resolution_x': 1920, 'resolution_y': 1080, 'resolution_percentage': 50})
    single(asset, 'DONE', submitted=9000, ended=8000, thumbnail='single.png')
    row = animation(asset, done(100, assigned_worker=worker), rendering(20, assigned_worker=other),
                    done(100, assigned_worker=worker), name='Flight', total_render_time_seconds=200)
    put(row, 'RENDERING', submitted=2000)
    shown = listed(admin_client, asset.project_id, 'Flight')
    assert {name: shown[name] for name in ('submitted_at', 'started_at', 'render_time_seconds', 'priority', 'size',
                                           'machines', 'videos', 'reason', 'thumbnail')} == {
        'submitted_at': '2026-01-02T11:26:40Z', 'started_at': '2026-01-02T11:41:40Z', 'render_time_seconds': 200,
        'priority': 1, 'size': {'width': 960, 'height': 540}, 'machines': sorted([worker.name, other.name]),
        'videos': 'none', 'reason': None, 'thumbnail': None}


def test_the_size(admin_client, asset):
    """#867: the render's own settings before the scene's; null when nobody knows."""
    settings = {'render.resolution_x': 800, 'render.resolution_y': 600}
    single(asset, 'QUEUED', name='Image', render_settings=settings)
    single(asset, 'QUEUED', name='Unknown')
    row = tiled_job(asset, *waiting(4), name='Tiles')
    TiledJob.objects.filter(pk=row.pk).update(render_settings={'render.resolution_percentage': 50})
    sizes = {row['name']: row['size'] for row in _renders(admin_client, asset)['results']}
    assert sizes == {'Image': {'width': 800, 'height': 600}, 'Unknown': None, 'Tiles': {'width': 32, 'height': 32}}


X, Y, PERCENT = 'render.resolution_x', 'render.resolution_y', 'render.resolution_percentage'
SCENE = {'resolution_x': 1920, 'resolution_y': 1080, 'resolution_percentage': 50}


@pytest.mark.parametrize('scene, settings', [
    *((None, {'unreal.resolution': value}) for value in (5, None, [1])),
    (SCENE, {X: '800'}), (SCENE, {X: None}), (SCENE, {Y: [600]}), (SCENE, {X: 800.5}), (SCENE, {X: True}),
    (SCENE, {PERCENT: '50'}), (SCENE, {PERCENT: {}}), (SCENE, {X: 10, Y: 10, PERCENT: 1}),
    (SCENE, [1]), ({**SCENE, 'resolution_x': 'wide'}, {}), ({**SCENE, 'resolution_percentage': 0}, {}), ([1], {}), ('x', {}),
], ids=str)
def test_a_size_of_an_odd_type(admin_client, asset, scene, settings):
    """#867: values nobody checked, and a side that rounds down to 0: no size, and the list still answers."""
    Asset.objects.filter(pk=asset.pk).update(scene_info=scene)
    single(asset, 'QUEUED', name='Image', render_settings=settings)
    Animation.objects.filter(pk=animation(asset, name='Film').pk).update(render_settings=settings)
    sizes = {row['name']: row['size'] for row in _renders(admin_client, asset)['results']}
    without = None if settings != [1] else {'width': 960, 'height': 540}  # settings that are no object say nothing
    assert sizes == {'Image': without, 'Film': without}


def test_the_size_of_an_unreal_image(admin_client, asset):
    """#867: Unreal's own setting counts for an Unreal job only, and only as two positive numbers."""
    for name, value in (('Good', [64, 36]), ('Odd', 5), ('Zero', [0, 36]), ('Blender', [64, 36])):
        single(asset, 'QUEUED', name=name, render_settings={'unreal.resolution': value})
    Job.objects.exclude(name='Blender').update(renderer='UNREAL', engine_build='5.8.4-58902052')
    sizes = {row['name']: row['size'] for row in _renders(admin_client, asset)['results']}
    assert sizes == {'Good': {'width': 64, 'height': 36}, 'Odd': None, 'Zero': None, 'Blender': None}


def test_the_reason(admin_client, asset):
    """#867: the text of a failed render, none for one that waits for its next try, and one for a deleted part."""
    single(asset, 'ERROR', name='Failed', error_message='No camera.')
    single(asset, 'QUEUED', name='TriesAgain', error_message='Failed on 1 machine.')
    single(asset, 'CANCELED', name='Canceled', error_message='Left over.')
    put(tiled_job(asset, *[{'status': JobStatus.ERROR}] * 4, name='Tiles'), 'ERROR', error_message='4 of 4 tiles failed.')
    put(tiled_job(asset, *[done(5)] * 3, name='Deleted'), 'RENDERING')
    put(tiled_job(asset, *[done(5)] * 3, name='Settled'), 'ERROR', error_message='Tile assembly failed: A tile was deleted.')
    shown = {row['name']: (row['state'], row['reason']) for row in _renders(admin_client, asset)['results']}
    assert shown == {
        'Failed': ('failed', 'No camera.'), 'TriesAgain': ('waiting', None), 'Canceled': ('canceled', None),
        'Tiles': ('failed', '4 of 4 tiles failed.'), 'Settled': ('failed', 'Tile assembly failed: A tile was deleted.'),
        'Deleted': ('failed', "A part of this render was deleted, so it cannot be finished; create it again."),
    }


@pytest.mark.parametrize('statuses, videos, reason', [
    (['PENDING'], 'building', None), (['DONE', 'ASSEMBLING'], 'building', None), (['ASSEMBLING', 'DONE'], 'building', None),
    (['ERROR', 'DONE'], 'ready', None), (['DONE', 'ERROR'], 'failed', 'FFmpeg failed.'),
])
def test_the_videos_of_an_animation(admin_client, asset, statuses, videos, reason):
    """#867: one that is not there yet, else the newest; a failed one gives its reason."""
    row = put(animation(asset, done(5), name='Film'), 'DONE', ended=5)
    for status in statuses:
        AnimationVideo.objects.create(animation=row, settings={}, status=status,
                                      error='FFmpeg failed.' if status == 'ERROR' else '')
    shown = listed(admin_client, asset.project_id)
    assert (shown['videos'], shown['reason']) == (videos, reason)


def test_who_sees_it(admin_client, worker_with_token):
    """#867: the owner without machine names; somebody else 404; a worker and a connected computer 403."""
    ann, bob = make_user('ann'), make_user('bob')
    asset = plain_asset(make_project(ann))
    worker, worker_client = worker_with_token
    row = animation(asset, rendering(5, assigned_worker=worker), name='Film')
    job, = add_pieces(asset, [rendering(5, assigned_worker=worker, name='Image')])
    urls = [f'{PROJECTS}{asset.project_id}/renders/{rest}' for rest in ('', f'animation/{row.pk}/pictures/')]
    assert {name: listed(admin_client, asset.project_id, name)['machines'] for name in ('Film', 'Image')} == {
        'Film': [worker.name], 'Image': [worker.name]}
    for url in urls:
        mine = sign_in(ann).get(url)
        assert mine.status_code == 200 and worker.name not in str(mine.data) and worker.hostname not in str(mine.data)
        assert sign_in(bob).get(url).status_code == 404
        assert worker_client.get(url).status_code == 403
        assert client_token_client(ann, 'blender').get(url).status_code == 403
    assert [row['machines'] for row in sign_in(ann).get(urls[0]).data['results']] == [None, None]


def _fill(asset, number):
    put(animation(asset, done(100), rendering(0), *waiting(3), name=f'Anim{number}'), 'RENDERING', submitted=number + 5)
    put(tiled_job(asset, done(100), {'status': JobStatus.ERROR}, rendering(0), *waiting(1),
                  name=f'Tiles{number}'), 'RENDERING')
    in_tiles = animation(asset, name=f'Grid{number}', tiling_config='2x2')
    frame = in_tiles.frames.create(frame_number=1, status='ERROR', error_message='Frame assembly failed: x')
    add_pieces(asset, [done(10, animation_frame=frame)] * 4, animation=in_tiles)
    put(in_tiles, 'ERROR', ended=5)
    AnimationVideo.objects.create(animation=in_tiles, settings={}, status='PENDING')
    single(asset, 'DONE', ended=100, name=f'Single{number}')


def test_it_costs_the_same_for_one_and_twenty_five(admin_client, asset):
    """#867: one render of each kind or twenty-five: the same number of queries, and none of them writes."""
    counts = []
    for upto in (1, 25):
        for number in range(1 if upto == 25 else 0, upto):
            _fill(asset, number)
        _renders(admin_client, asset, '?limit=1000')
        with CaptureQueriesContext(connection) as queries:
            shown = _renders(admin_client, asset, '?limit=1000')
        assert shown['count'] == len(shown['results']) == 4 * upto
        assert not [query for query in queries if query['sql'].startswith(('INSERT', 'UPDATE', 'DELETE'))]
        counts.append(len(queries))
    assert counts[0] == counts[1]


def test_the_schema(admin_client):
    """#867: every field is described and the values are named."""
    parts = SchemaGenerator().get_schema(request=None, public=True)
    schemas, paths = parts['components']['schemas'], parts['paths']
    for name in ('ProjectRender', 'ProjectRenders', 'RenderPicture', 'RenderPictures'):
        assert all(field.get('description') for field in schemas[name]['properties'].values()), name
    assert schemas['ProjectRenderVideosEnum']['enum'] == ['none', 'building', 'ready', 'failed']
    assert schemas['ProjectRenderActionEnum']['enum'] == [
        'pause', 'resume', 'cancel', 'retry', 'retry_assembly', 'delete', 'download', 'priority']
    assert {item['name'] for item in paths['/api/projects/{id}/renders/']['get']['parameters']} == {'id', 'limit'}
    strip = paths['/api/projects/{id}/renders/{kind}/{render_id}/pictures/']['get']['parameters']
    kind = next(item for item in strip if item['name'] == 'kind')
    assert set(kind['schema']['enum']) == {'animation', 'tiled', 'single', 'sequence'}
