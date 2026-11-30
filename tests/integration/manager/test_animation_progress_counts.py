# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for an animation's ``completed_frames`` and ``progress``
in the animation API (#399).

A tiled animation counted its done frames once per tile job, because the
viewset counted ``jobs`` and ``frames`` over one join: 2 done of 3 frames
answered 24 on a 2x2 grid and 54 on 3x3.  Tile jobs stay after assembly,
so the wrong count never cleared.

Covers: a tiled animation (2x2 and 3x3, tile jobs present, frames 1-2 DONE
and 3 pending) answers 2 of 3 in the list and the detail; an untiled
animation still counts its DONE frame jobs; the list's query count does
not grow with the number of animations, and one with nothing done answers 0.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.constants import TilingConfiguration
from workers.models import Animation, AnimationFrame, AnimationFrameStatus, Job, JobStatus

pytestmark = pytest.mark.django_db

LIST_URL = '/api/animations/'
DETAIL_URL = '/api/animations/{}/'
TILED = [
    pytest.param(TilingConfiguration.TILE_2X2, 4, id='2x2'),
    pytest.param(TilingConfiguration.TILE_3X3, 9, id='3x3'),
]


def _animation(project, asset, name, tiling):
    return Animation.objects.create(
        project=project, asset=asset, name=name, output_file_pattern='//render/f_####.png',
        start_frame=1, end_frame=3, tiling_config=tiling,
    )


def _tiled(project, asset, tiling, tiles, name='Tiled399'):
    """Frames 1-2 DONE with every tile job DONE; frame 3 PENDING with its tile jobs QUEUED (no signals)."""
    animation = _animation(project, asset, name, tiling)
    jobs = []
    for number in (1, 2, 3):
        done = number < 3
        frame = AnimationFrame.objects.create(
            animation=animation, frame_number=number,
            status=AnimationFrameStatus.DONE if done else AnimationFrameStatus.PENDING,
        )
        jobs += [
            Job(animation=animation, animation_frame=frame, asset=asset, name=f'{name}_{number}_{tile}',
                output_file_pattern=f'tiles/{frame.pk}/tile_{tile}_####.png', start_frame=number,
                end_frame=number, status=JobStatus.DONE if done else JobStatus.QUEUED)
            for tile in range(tiles)
        ]
    Job.objects.bulk_create(jobs)
    return animation


def _untiled(project, asset, name='Untiled399'):
    """Frames 1-2 DONE, frame 3 QUEUED: one job per frame, no frame rows."""
    animation = _animation(project, asset, name, TilingConfiguration.NONE)
    Job.objects.bulk_create([
        Job(animation=animation, asset=asset, name=f'{name}_{number}', output_file_pattern='//render/f_####.png',
            start_frame=number, end_frame=number, status=JobStatus.DONE if number < 3 else JobStatus.QUEUED)
        for number in (1, 2, 3)
    ])
    return animation


def _list_row(client, animation):
    resp = client.get(LIST_URL)
    assert resp.status_code == 200
    return next(row for row in resp.json() if row['id'] == animation.pk)


def _detail(client, animation):
    resp = client.get(DETAIL_URL.format(animation.pk))
    assert resp.status_code == 200
    return resp.json()


@pytest.mark.parametrize('tiling, tiles', TILED)
def test_tiled_animation_counts_each_done_frame_once(admin_client, project, asset, tiling, tiles):
    """#399: a tiled animation with its tile jobs present answers 2 of 3 in the list and the detail."""
    animation = _tiled(project, asset, tiling, tiles)
    assert Job.objects.filter(animation=animation).count() == 3 * tiles

    for answer in (_list_row(admin_client, animation), _detail(admin_client, animation)):
        assert answer['completed_frames'] == 2
        assert answer['total_frames'] == 3
        assert answer['progress'] == '2 of 3 frames complete'


def test_untiled_animation_counts_done_frame_jobs(admin_client, project, asset):
    """#399: an untiled animation still counts its DONE frame jobs, list and detail."""
    animation = _untiled(project, asset)

    for answer in (_list_row(admin_client, animation), _detail(admin_client, animation)):
        assert answer['completed_frames'] == 2
        assert answer['progress'] == '2 of 3 frames complete'


def _list_queries(client):
    with CaptureQueriesContext(connection) as captured:
        resp = client.get(LIST_URL)
    assert resp.status_code == 200
    return len(captured), resp.json()


def test_list_query_count_does_not_grow_per_animation(admin_client, project, asset):
    """#399: the list does no query per animation row.

    Guards the count subqueries' ``Coalesce`` (a subquery that finds no row
    is null, and null falls back to a query per row, so the animations with
    nothing done must answer 0 from the annotation) and the viewset's
    ``select_related`` (``project_details`` reads ``project.blender_version``).
    The #399 regression test itself is the parametrized 2x2/3x3 test above.
    One unmeasured request first, so a backend's one-time first-use query
    cannot raise the 2-row count above the 10-row count.
    """
    _tiled(project, asset, TilingConfiguration.TILE_2X2, 4, name='TiledA')
    _untiled(project, asset, name='UntiledA')
    assert admin_client.get(LIST_URL).status_code == 200
    few, rows = _list_queries(admin_client)
    assert len(rows) == 2

    for index in range(3):
        _tiled(project, asset, TilingConfiguration.TILE_3X3, 9, name=f'TiledB{index}')
        _untiled(project, asset, name=f'UntiledB{index}')
    fresh = _animation(project, asset, 'FreshTiled', TilingConfiguration.TILE_2X2)
    AnimationFrame.objects.create(animation=fresh, frame_number=1)
    _animation(project, asset, 'FreshUntiled', TilingConfiguration.NONE)
    many, rows = _list_queries(admin_client)

    assert len(rows) == 10
    assert many == few
    counts = {row['name']: (row['completed_frames'], row['progress']) for row in rows}
    assert counts.pop('FreshTiled') == counts.pop('FreshUntiled') == (0, '0 of 3 frames complete')
    assert set(counts.values()) == {(2, '2 of 3 frames complete')}
