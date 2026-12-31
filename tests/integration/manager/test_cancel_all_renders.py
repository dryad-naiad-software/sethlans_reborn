# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the renders a project's cancel-all ends: the same end as their own cancel (#874)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.row_lock_sql import captured_sql
from workers.models import Animation, AnimationFrame, Job, JobStatus, TiledJob
from workers.views import projects as project_views

from .delete_lock_helpers import lock_statements, row_locks
from .estimate_helpers import NOW, animation, done, rendering, tiled_job, waiting
from .requeue_tile_helpers import anim, finish_tiles, media_root
from .test_cancel_render import act, state
from .test_project_cards import PROJECTS, put

__all__ = ['anim', 'media_root']
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]


def cancel_all(client, project_id):
    answer = client.post(f'{PROJECTS}{project_id}/cancel_all_jobs/')
    assert answer.status_code == 200, answer.content
    return answer.data['canceled']


def stored(row):
    """What the cancel writes on the render, its frames and its jobs."""
    row = type(row).objects.get(pk=row.pk)
    frames = list(row.frames.order_by('pk').values_list('status', 'error_message')) if isinstance(row, Animation) else []
    jobs = list(row.jobs.order_by('pk').values_list('status', 'completed_at', 'assigned_worker', 'is_paused'))
    return row.status, row.completed_at, row.error_message, frames, jobs


def test_the_same_stored_state_as_the_renders_own_cancel(admin_client, asset, anim):
    """#874: animation, tiled image and animation in tiles; "Try again" then opens each one."""
    first, second = anim.frames.order_by('frame_number')
    AnimationFrame.objects.filter(pk=first.pk).update(status='DONE')
    lost = second.tile_jobs.order_by('pk').first().pk
    rows = [put(animation(asset, done(5), rendering(5), *waiting(1)), 'RENDERING'),
            put(tiled_job(asset, done(5), *waiting(3, is_paused=True)), 'RENDERING'), anim]
    finish_tiles(rows[1].jobs.filter(status=JobStatus.DONE))
    Job.objects.filter(pk=lost).update(status=JobStatus.QUEUED)
    ends = []
    for cancel in (lambda: [act(admin_client, row) for row in rows], lambda: cancel_all(admin_client, asset.project_id)):
        cancel()
        ends.append([stored(row) for row in rows])
        assert {end[:3] for end in ends[-1]} == {(JobStatus.CANCELED, NOW, '')}
        for row in rows:
            assert act(admin_client, row, 'requeue').status_code == 200
            assert state(row) == JobStatus.RENDERING
    assert ends[0] == ends[1]
    assert [status for status, _text in ends[0][2][3]] == ['DONE', 'ERROR']


def test_a_render_requeued_meanwhile_stays_open(admin_client, asset, mocker):
    """#874: a failed piece that waits again keeps its render open; the other renders end."""
    kept, ended = (put(make(asset, *waiting(1), {'status': JobStatus.ERROR}), 'RENDERING')
                   for make in (animation, tiled_job))
    failed = kept.jobs.get(status=JobStatus.ERROR).pk
    end_parents = project_views.end_parents

    def requeued_first(rows, now):
        Job.objects.filter(pk=failed).update(status=JobStatus.QUEUED, completed_at=None)
        return end_parents(rows, now)

    mocker.patch.object(project_views, 'end_parents', requeued_first)
    cancel_all(admin_client, asset.project_id)
    assert (state(kept), state(ended)) == (JobStatus.RENDERING, JobStatus.CANCELED)


@pytest.mark.parametrize('make', [animation, tiled_job], ids=['animation', 'tiled'])
def test_the_number_of_queries_does_not_grow(admin_client, asset, make):
    """#874: many open renders are ended together."""
    counts = []
    for renders in (1, 4):
        for number in range(renders):
            row = put(make(asset, *waiting(2)), 'RENDERING')
            type(row).objects.filter(pk=row.pk).update(name=f'Render {renders}-{number}')
        with CaptureQueriesContext(connection) as queries:
            assert cancel_all(admin_client, asset.project_id) == 2 * renders
        counts.append(len(queries))
    assert counts[0] == counts[1]


def test_the_lock_order(admin_client, asset, anim):
    """#874: Job rows, tiled jobs, frames, animations; the order of every other writer."""
    tiled_job(asset, *waiting(1))
    Job.objects.filter(pk=anim.jobs.first().pk).update(status=JobStatus.QUEUED)
    with row_locks(), CaptureQueriesContext(connection) as queries:
        cancel_all(admin_client, asset.project_id)
    assert [table for _index, table, _sql in lock_statements(captured_sql(queries))] == [
        'workers_project', 'workers_job', 'workers_tiledjob', 'workers_animationframe', 'workers_animation']
    assert set(TiledJob.objects.values_list('status', flat=True)) == {'CANCELED'}
