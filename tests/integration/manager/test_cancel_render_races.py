# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for what happens beside the cancel of an animation or tiled image (#874).

SQLite has one writer, so a race is shown by running the other request's committed write between two steps
of the cancel; the locks PostgreSQL and MySQL would take are read from the SQL.
"""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.row_lock_sql import captured_sql
from workers.models import Job, JobStatus, TiledJob
from workers.parent_dispatch import dispatch_for_job
from workers.parent_status import _LOCK_SENTINEL
from workers.views.animations import AnimationViewSet
from workers.views.tiled_jobs import TiledJobViewSet

from .delete_lock_helpers import WRITE, lock_statements, row_locks
from .estimate_helpers import animation, done, rendering, tiled_job, waiting
from .requeue_tile_helpers import anim, media_root
from .test_cancel_render import BOTH, act, state
from .test_project_cards import put
from .worker_write_race_helpers import JOBS_URL, claim, run_after

__all__ = ['anim', 'media_root']
pytestmark = pytest.mark.django_db


def just_before(mocker, row, other):
    """Run and commit ``other`` after the cancel read ``row`` and before it takes its first lock."""
    viewset = TiledJobViewSet if isinstance(row, TiledJob) else AnimationViewSet
    run_after(mocker, (viewset, 'get_object'), other, once=True)


@BOTH
def test_a_piece_claimed_just_before(admin_client, asset, worker_with_token, make, mocker):
    """#874: the claim that got in first is canceled too, and the worker's report is refused."""
    worker, worker_client = worker_with_token
    row = make(asset, *waiting(1))
    job = row.jobs.get()
    just_before(mocker, row, lambda: claim(worker, worker_client, job.pk))
    assert act(admin_client, row).data == {'canceled': 1}
    report = worker_client.patch(f'{JOBS_URL}{job.pk}/', {'status': 'DONE', 'render_time_seconds': 5}, format='json')
    assert report.status_code == 409
    job.refresh_from_db()
    assert (job.status, state(row)) == (JobStatus.CANCELED, JobStatus.CANCELED)


def test_a_claim_after_the_cancel_is_refused(admin_client, asset, worker_with_token):
    """#874: nobody gets a piece of a canceled render."""
    worker, worker_client = worker_with_token
    row = animation(asset, *waiting(1))
    job = row.jobs.get()
    act(admin_client, row)
    answer = worker_client.post(f'{JOBS_URL}{job.pk}/claim/', {'worker_id': worker.pk}, format='json')
    assert (answer.status_code, state(row)) == (409, JobStatus.CANCELED)


def _finish(job):
    """The worker's DONE is committed; its refresh of the parent is still to come."""
    Job.objects.filter(pk=job.pk).update(status=JobStatus.DONE, render_time_seconds=7)


@pytest.mark.parametrize('make, end', [(animation, 'DONE'), (tiled_job, 'ASSEMBLING')], ids=['animation', 'tiled'])
def test_the_last_piece_finishes_first(admin_client, asset, make, end, mocker):
    """#874: nothing is left to cancel: 409, and the render ends as if nobody had asked."""
    row = put(make(asset, *[done(5)] * 3, rendering(5)), 'RENDERING')
    job = row.jobs.get(status=JobStatus.RENDERING)
    just_before(mocker, row, lambda: _finish(job))
    assert act(admin_client, row).status_code == 409
    assert state(row) == JobStatus.RENDERING
    dispatch_for_job(job)
    assert state(row) == end


@BOTH
def test_a_piece_finishes_first_and_others_were_open(admin_client, asset, make, mocker):
    """#874: the finished piece is kept and counted; its late refresh does not open the render again."""
    row = put(make(asset, rendering(5), *waiting(3)), 'RENDERING')
    job = row.jobs.get(status=JobStatus.RENDERING)
    just_before(mocker, row, lambda: _finish(job))
    assert act(admin_client, row).data == {'canceled': 3}
    ended = type(row).objects.get(pk=row.pk).completed_at
    dispatch_for_job(job)
    assert (state(row), row.completed_at, row.total_render_time_seconds) == (JobStatus.CANCELED, ended, 7)


@BOTH
def test_deleting_the_canceled_pieces_changes_nothing(admin_client, asset, make):
    """#874: the render is not DONE because only finished pieces are left, nor failed because one is missing."""
    row = put(make(asset, done(5), *waiting(1)), 'RENDERING')
    act(admin_client, row)
    assert admin_client.delete(f'{JOBS_URL}{row.jobs.get(status=JobStatus.CANCELED).pk}/').status_code == 204
    dispatch_for_job(row.jobs.get())
    assert state(row) == JobStatus.CANCELED


def test_a_render_deleted_meanwhile_is_a_404(admin_client, asset, mocker):
    """#874: gone between the read and the lock."""
    row = tiled_job(asset, *waiting(1))
    just_before(mocker, row, lambda: TiledJob.objects.filter(pk=row.pk).delete())
    assert act(admin_client, row).status_code == 404


@pytest.mark.parametrize('of', [True, False], ids=['postgresql', 'mariadb'])
def test_the_lock_order(admin_client, anim, of):
    """#874: every Job row first, then the frames, both in ascending id, then the parent; no write comes earlier."""
    Job.objects.filter(pk=anim.jobs.first().pk).update(status=JobStatus.QUEUED)
    with row_locks(of), CaptureQueriesContext(connection) as queries:
        assert act(admin_client, anim).status_code == 200
    sqls = captured_sql(queries)
    locks = lock_statements(sqls)
    assert [table for _index, table, _sql in locks] == [
        'workers_job', 'workers_animationframe', 'workers_animation']
    assert all(re.search(r'ORDER BY (1|"workers_\w+"\."id") ASC', sql) for _index, _table, sql in locks[:2])
    assert '"status" IN' not in locks[0][2]  # a canceled or failed piece that is being requeued is waited for
    writes = [index for index, sql in enumerate(sqls) if WRITE.match(sql) and _LOCK_SENTINEL not in sql]
    assert writes and min(writes) > locks[-1][0]
