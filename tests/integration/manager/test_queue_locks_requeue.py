# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the queue's requeue, pause and cancel paths (issues #252, #413, #422).

* #252: every requeue path clears the previous attempt's ``output_file`` and ``thumbnail`` and deletes the
  files on commit (a rollback keeps them); no server-side thumbnail is made from the stale file.
* #413: the cascade pause, unpause and requeue lock the parent's Job rows by ascending pk, then update that id list.
* #422: ``cancel_all_jobs`` of a Blender project locks the Project row, then the Job rows by ascending pk.

The cancel-all, cascade write-slice, thumbnail and media tests are in ``test_queue_locks_writes.py``.

Row locks are emulated as in the other lock tests: the clause is kept as a trailing comment.
"""

import re
from unittest.mock import patch

import pytest
from django.db import transaction

from workers.models import Job, JobStatus
from workers.views.stuck_jobs import requeue_or_fail, requeue_uncounted

from .job_retry_helpers import blender_job, blender_worker, fail_on
from .queue_locks_helpers import (  # noqa: F401 - media_root is an autouse fixture
    ANIMATIONS, BY_PK, STORAGE, job_write, lock_index, make_animation, media_root, rendering_job, statements,
    stored_files,
)

pytestmark = pytest.mark.django_db
JOBS = '/api/jobs/'


def _cleared(job, names):
    job.refresh_from_db()
    assert not job.output_file and not job.thumbnail
    assert not any(STORAGE.exists(name) for name in names.values()), names


class TestRequeuedJobsLoseTheirFiles:
    """Issue #252."""

    @pytest.mark.parametrize('requeue', [
        lambda job: requeue_or_fail(job, 'reaped'),
        lambda job: requeue_uncounted(job, 'taken back'),
    ], ids=['requeue_or_fail', 'requeue_uncounted'])
    def test_helpers_clear_both_fields_and_delete_on_commit(self, asset, django_capture_on_commit_callbacks, requeue):
        """#252: the reaper, release, hand-back and yield paths all end here."""
        job = rendering_job(asset)
        names = stored_files(job)
        with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
            job = Job.objects.select_for_update().get(pk=job.pk)
            assert requeue(job) == JobStatus.QUEUED
            assert all(STORAGE.exists(name) for name in names.values())  # not before the commit
        _cleared(job, names)
        assert job.status == JobStatus.QUEUED

    def test_a_rollback_keeps_the_stored_files(self, asset, django_capture_on_commit_callbacks):
        """#252: a requeue that rolls back leaves the row and its files alone."""
        job = rendering_job(asset)
        names = stored_files(job)
        with django_capture_on_commit_callbacks(execute=True):
            with pytest.raises(RuntimeError), transaction.atomic():
                requeue_or_fail(Job.objects.select_for_update().get(pk=job.pk), 'reaped')
                raise RuntimeError('rolled back')
        job.refresh_from_db()
        assert job.status == JobStatus.RENDERING
        assert job.output_file.name == names['output_file'] and job.thumbnail.name == names['thumbnail']
        assert all(STORAGE.exists(name) for name in names.values())

    def test_no_server_side_thumbnail_from_the_stale_file(self, asset, django_capture_on_commit_callbacks):
        """#252: a requeued job without a thumbnail does not get one generated from the old output."""
        job = rendering_job(asset)
        stored_files(job, thumbnail=False)
        with patch('workers.image_utils.generate_thumbnail') as generate:
            with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
                requeue_or_fail(Job.objects.select_for_update().get(pk=job.pk), 'reaped')
        generate.assert_not_called()
        job.refresh_from_db()
        assert not job.thumbnail

    def test_admin_requeue(self, admin_client, asset, django_capture_on_commit_callbacks):
        """#252: ``POST /api/jobs/<id>/requeue/``."""
        job = blender_job(asset)
        names = stored_files(job, status=JobStatus.ERROR)
        with django_capture_on_commit_callbacks(execute=True):
            assert admin_client.post(f'{JOBS}{job.pk}/requeue/').status_code == 200
        _cleared(job, names)

    def test_admin_patch_to_queued(self, admin_client, asset, django_capture_on_commit_callbacks):
        """#252: an admin PATCH of the status to QUEUED starts fresh like ``requeue/``."""
        job = blender_job(asset)
        names = stored_files(job, status=JobStatus.CANCELED)
        with django_capture_on_commit_callbacks(execute=True):
            resp = admin_client.patch(f'{JOBS}{job.pk}/', {'status': 'QUEUED'}, format='json')
        assert resp.status_code == 200, resp.data
        _cleared(job, names)

    def test_cascade_requeue_reads_the_names_before_its_update(
            self, admin_client, asset, django_capture_on_commit_callbacks):
        """#252: the cascade requeue is a queryset update; it still deletes the failed children's files."""
        children = list(Job.objects.filter(animation=make_animation(admin_client, asset)))
        names = [stored_files(job, status=JobStatus.ERROR) for job in children[:2]]
        with django_capture_on_commit_callbacks(execute=True):
            assert admin_client.post(f'{ANIMATIONS}{children[0].animation_id}/requeue/').status_code == 200
        for job, stored in zip(children[:2], names):
            _cleared(job, stored)

    def test_retry_on_another_machine(self, make_worker_client, asset, django_capture_on_commit_callbacks):
        """#252: a worker's ERROR report that is retried elsewhere drops the failed attempt's files."""
        a, a_client = blender_worker(make_worker_client, 'ql-a')
        blender_worker(make_worker_client, 'ql-b')
        job = blender_job(asset)
        names = stored_files(job)
        with django_capture_on_commit_callbacks(execute=True):
            fail_on(a, a_client, job)
        job.refresh_from_db()
        assert job.status == JobStatus.QUEUED
        _cleared(job, names)


class TestCascadeLockOrder:
    """Issue #413."""

    @pytest.mark.parametrize('action', ['pause', 'unpause', 'requeue'])
    def test_job_rows_are_locked_by_pk_before_the_update(self, admin_client, asset, action):
        """#413: ``SELECT ... ORDER BY pk FOR UPDATE`` first, then ``UPDATE ... WHERE id IN (that list)``."""
        animation = make_animation(admin_client, asset)
        children = Job.objects.filter(animation=animation)
        if action == 'unpause':
            children.update(is_paused=True)
        if action == 'requeue':
            children.update(status=JobStatus.ERROR)
        resp, sqls = statements(lambda: admin_client.post(f'{ANIMATIONS}{animation.pk}/{action}/'))
        assert resp.status_code == 200
        lock = lock_index(sqls, 'workers_job')
        assert re.search(BY_PK, sqls[lock]), sqls[lock]
        write = job_write(sqls)
        assert lock < write
        assert re.search(r'WHERE "workers_job"\."id" IN \(', sqls[write]), sqls[write]
        assert 'animation_id' not in sqls[write]


class TestCancelAllLockOrder:
    """Issue #422."""

    def test_project_row_then_job_rows_by_pk_before_the_update(self, admin_client, asset):
        """#422: the order of a project delete (Project, then Job rows by pk), before the bulk cancel."""
        blender_job(asset, 'CancelA')
        blender_job(asset, 'CancelB')
        resp, sqls = statements(lambda: admin_client.post(f'/api/projects/{asset.project.pk}/cancel_all_jobs/'))
        assert resp.status_code == 200 and resp.data == {'canceled': 2}
        project_lock = lock_index(sqls, 'workers_project')
        job_lock = lock_index(sqls, 'workers_job')
        assert project_lock < job_lock < job_write(sqls)
        assert re.search(BY_PK, sqls[job_lock]), sqls[job_lock]
        assert 'JOIN' not in sqls[job_lock]
