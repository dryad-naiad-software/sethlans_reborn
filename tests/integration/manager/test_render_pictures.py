# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the pictures of one render (#867)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.row_lock_sql import captured_sql
from workers.models import AnimationFrame, Job

from .estimate_helpers import add_pieces, animation, done, plain_asset, rendering, tiled_job, waiting
from .test_project_cards import PROJECTS, put, single

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]
MEDIA = 'http://testserver/media/'


def _strip(client, asset, kind, row, query=''):
    answer = client.get(f'{PROJECTS}{asset.project_id}/renders/{kind}/{row.pk}/pictures/{query}')
    assert answer.status_code == 200, answer.data
    return answer.data


def _frame(number, ended_ago=1000, thumbnail='small.png'):
    return done(5, ended_ago, start_frame=number, end_frame=number, thumbnail=thumbnail, output_file=f'f{number}.png')


def test_an_animation(admin_client, asset):
    """#867: the finished frames in frame order; one without a preview keeps its place."""
    row = animation(asset, _frame(3), _frame(1, thumbnail=''), rendering(5), *waiting(1))
    assert _strip(admin_client, asset, 'animation', row) == {'total': 4, 'done': 2, 'pictures': [
        {'frame': 1, 'thumbnail': None, 'image': f'{MEDIA}f1.png', 'large': None},
        {'frame': 3, 'thumbnail': f'{MEDIA}small.png', 'image': f'{MEDIA}f3.png', 'large': None}]}


@pytest.mark.parametrize('query, frames', [
    ('?limit=4', [10, 40, 60, 100]), ('?limit=1', [60]), ('?limit=2', [10, 60]), ('?limit=60', list(range(10, 101, 10))),
])
def test_a_few_of_many(admin_client, asset, query, frames):
    """#867: evenly spread, with the first frame and the one that finished last, here frame 60."""
    row = animation(asset, *(_frame(number, 5 if number == 60 else 1000) for number in range(10, 101, 10)))
    shown = _strip(admin_client, asset, 'animation', row, query)
    assert ([picture['frame'] for picture in shown['pictures']], shown['done']) == (frames, 10)


def test_an_animation_in_tiles(admin_client, asset):
    """#867: the joined frames, never a tile; the frame whose tile ended last is the newest."""
    row = animation(asset, tiling_config='2x2')
    put(row, 'RENDERING', end_frame=6)
    for number in range(1, 6):
        frame = AnimationFrame.objects.create(animation=row, frame_number=number, status='DONE' if number < 5 else 'ERROR',
                                              output_file=f'joined{number}.png', thumbnail='joined.png')
        add_pieces(asset, [done(5, 10 if number == 2 else 1000 - number, animation_frame=frame, thumbnail='tile.png')] * 4,
                   animation=row)
    shown = _strip(admin_client, asset, 'animation', row, '?limit=2')
    assert shown == {'total': 6, 'done': 4, 'pictures': [
        {'frame': number, 'thumbnail': f'{MEDIA}joined.png', 'image': f'{MEDIA}joined{number}.png', 'large': None}
        for number in (1, 2)]}


def test_a_tiled_and_a_single_image(admin_client, asset):
    """#867: nothing while tiles render, then the joined image; the image of a job of its own."""
    tiles = put(tiled_job(asset, done(5, thumbnail='tile.png'), *waiting(3)), 'RENDERING')
    assert _strip(admin_client, asset, 'tiled', tiles) == {'total': 1, 'done': 0, 'pictures': []}
    put(tiles, 'DONE', ended=5, output_file='joined.png')
    whole = {'total': 1, 'done': 1, 'pictures': [
        {'frame': None, 'thumbnail': None, 'image': f'{MEDIA}joined.png', 'large': None}]}
    assert _strip(admin_client, asset, 'tiled', tiles) == whole
    image = single(asset, 'DONE', ended=5, output_file='joined.png')
    assert _strip(admin_client, asset, 'single', image) == whole


def test_a_render_that_is_not_in_the_project(admin_client, asset):
    """#867: 404 for another project's render, a piece of a larger one, an unknown kind or id; 400 for a wrong limit."""
    other = plain_asset(type(asset.project).objects.create(name='Other', blender_version=asset.project.blender_version))
    row, elsewhere = animation(asset, done(5)), animation(other, done(5))
    base = f'{PROJECTS}{asset.project_id}/renders/'
    for rest in (f'animation/{elsewhere.pk}', f'single/{Job.objects.filter(animation=row).get().pk}', f'movie/{row.pk}',
                 'animation/abc', 'tiled/123', f'animation/{10 ** 30}', 'animation/-1'):
        assert admin_client.get(f'{base}{rest}/pictures/').status_code == 404, rest
    for limit in (0, 61):
        assert admin_client.get(f'{base}animation/{row.pk}/pictures/?limit={limit}').status_code == 400


def test_a_long_animation_is_not_read_into_memory(admin_client, asset):
    """#867: the queries and the rows they give do not grow with the number of frames."""
    counts = []
    for number, name in ((20, 'Short'), (600, 'Long')):
        row = animation(asset, *(_frame(frame) for frame in range(1, number + 1)), name=name)
        _strip(admin_client, asset, 'animation', row)
        with CaptureQueriesContext(connection) as queries:
            shown = _strip(admin_client, asset, 'animation', row)
        assert (shown['done'], len(shown['pictures'])) == (number, 12)
        assert all('ROW_NUMBER' in sql for sql in captured_sql(queries) if '"output_file"' in sql)
        counts.append(len(queries))
    assert counts[0] == counts[1]
