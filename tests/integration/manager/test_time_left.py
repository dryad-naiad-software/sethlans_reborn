# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for ``estimated_seconds_left`` of animations and tiled jobs (#857).

Which stored jobs count, when there is no number, who sees it, and that a list costs the same
queries whatever its length.  The arithmetic is tested in ``tests/unit/manager/test_estimate_rules.py``.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.constants import TilingConfiguration
from workers.models import AnimationFrame, Job, JobStatus, Project, QueueSetting

from .accounts.helpers import make_project, make_user, sign_in
from .estimate_helpers import add_pieces, animation, done, plain_asset, rendering, tiled_job, waiting

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]

ANIMATIONS, TILED = '/api/animations/', '/api/tiled-jobs/'


def _left(client, url, row):
    """The number in the detail, which must be the one in the list."""
    detail = client.get(f'{url}{row.pk}/').data['estimated_seconds_left']
    assert next(item for item in client.get(url).data if str(item['id']) == str(row.pk))['estimated_seconds_left'] == detail
    return detail


def test_an_animation_and_a_tiled_job(admin_client, asset):
    """#857: 100 s a piece, one just started and three waiting: 400 s on one machine, rounded to 7 minutes."""
    pieces = [done(100), rendering(0), *waiting(3)]
    assert _left(admin_client, ANIMATIONS, animation(asset, *pieces)) == 420
    assert _left(admin_client, TILED, tiled_job(asset, *pieces)) == 420


def test_a_tiled_animation_counts_its_tiles(admin_client, asset):
    """#857: two frames of four tiles, 100 s a tile: the running tile and three waiting ones are left."""
    row = animation(asset, tiling_config=TilingConfiguration.TILE_2X2)
    for number, pieces in ((1, [done(100)] * 4), (2, [rendering(0), *waiting(3)])):
        frame = AnimationFrame.objects.create(animation=row, frame_number=number)
        add_pieces(asset, [{**piece, 'animation_frame': frame} for piece in pieces], animation=row)
    assert _left(admin_client, ANIMATIONS, row) == 420


@pytest.mark.parametrize('pieces', [
    lambda: [rendering(50), *waiting(3)], lambda: [done(100), *waiting(3)], lambda: [done(100), done(100)],
    lambda: [done(100), {'status': JobStatus.ERROR}],
], ids=['nothing-finished', 'only-waiting', 'all-finished', 'failed'])
def test_no_number(admin_client, asset, pieces):
    """#857: null before the first finished piece and while nothing renders."""
    assert _left(admin_client, ANIMATIONS, animation(asset, *pieces())) is None


@pytest.mark.parametrize('level', ['project', 'queue'])
@pytest.mark.parametrize('others, before, during', [
    (waiting(2), 300, None), ([], 120, 120), (waiting(1, is_paused=True), 120, 120),
], ids=['pieces-wait', 'only-running', 'only-a-paused-piece'])
def test_a_paused_project_or_queue(admin_client, asset, level, others, before, during):
    """#857: null while the pause holds waiting pieces back; the last running piece goes on, so its number stays."""
    row = animation(asset, done(100), rendering(0), *others)
    assert _left(admin_client, ANIMATIONS, row) == before
    if level == 'project':
        Project.objects.filter(pk=asset.project_id).update(is_paused=True)
    else:
        QueueSetting(queue_paused=True).save()
    assert _left(admin_client, ANIMATIONS, row) == during


@pytest.mark.parametrize('fields', [
    {'status': JobStatus.ERROR}, {'status': JobStatus.CANCELED}, {'status': JobStatus.QUEUED, 'is_paused': True},
], ids=['failed', 'canceled', 'paused'])
def test_a_piece_that_needs_somebody_first_does_not_count(admin_client, asset, fields):
    """#857: 300 s without it; once it waits in the queue again it counts."""
    row = animation(asset, done(100), rendering(0), *waiting(2), fields)
    assert _left(admin_client, ANIMATIONS, row) == 300
    Job.objects.filter(pk=row.jobs.order_by('pk').last().pk).update(status=JobStatus.QUEUED, is_paused=False)
    assert _left(admin_client, ANIMATIONS, row) == 420


def test_a_piece_past_its_time_leaves_time(admin_client, asset):
    """#857: the last piece runs far longer than the others: 5 % of 2,000 s are left, never 0."""
    assert _left(admin_client, ANIMATIONS, animation(asset, done(2000), rendering(90000))) == 120


def test_old_and_unusable_times_are_left_out(admin_client, asset):
    """#857: a stale render time, an end before the start and a missing time never change the number."""
    broken_end = done(100)
    broken_end['completed_at'] = broken_end['started_at']
    row = animation(
        asset, done(100, render_time_seconds=99999), broken_end, {**done(100), 'started_at': None},
        rendering(0), *waiting(1, render_time_seconds=99999, completed_at=broken_end['completed_at']))
    assert _left(admin_client, ANIMATIONS, row) == 180  # 200 s


def test_only_the_newest_fifty_pieces_count(admin_client, asset):
    """#857: fifty new pieces of 60 s; the old one of 100,000 s is forgotten."""
    row = animation(asset, done(100000, ended_ago=5000), *[done(60)] * 50, rendering(0), *waiting(1))
    assert _left(admin_client, ANIMATIONS, row) == 120


def test_a_person_sees_the_number_of_their_own_render_only():
    """#857: the number follows the render: the owner has it, another person gets no render at all."""
    ann, bob = sign_in(make_user('ann')), sign_in(make_user('bob'))
    owner = make_user('carl')
    row = animation(plain_asset(make_project(owner)), done(100), rendering(0), *waiting(3))
    assert _left(sign_in(owner), ANIMATIONS, row) == 420
    for other in (ann, bob):
        assert other.get(f'{ANIMATIONS}{row.pk}/').status_code == 404
        assert other.get(ANIMATIONS).data == []


@pytest.mark.parametrize('url, make', [(ANIMATIONS, animation), (TILED, tiled_job)], ids=['animations', 'tiled-jobs'])
def test_a_list_costs_the_same_for_one_and_twenty(admin_client, asset, url, make):
    """#857: one row or twenty, each rendering, the same number of queries, and none of them writes."""
    counts = []
    for upto in (1, 20):
        for number in range(1 if upto == 20 else 0, upto):
            make(asset, done(100), rendering(0), *waiting(3), name=f'Estimate{number}')
        admin_client.get(url)
        with CaptureQueriesContext(connection) as queries:
            rows = admin_client.get(url).data
        assert [row['estimated_seconds_left'] for row in rows] == [420] * upto
        assert not [query for query in queries if query['sql'].startswith(('INSERT', 'UPDATE', 'DELETE'))]
        counts.append(len(queries))
    assert counts[0] == counts[1]
