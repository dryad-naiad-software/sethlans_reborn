# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the queue's bulk writes and cancel-all (issues #252, #413, #422).

Writes in slices (SQLite's bound-parameter limit), the cancel-all lock query and 404, a thumbnail that must not
land after a requeue, and the ``/media/`` cache header.
"""

from unittest.mock import patch

import pytest
from django.db import transaction

from workers.models import Job, JobStatus

from .job_retry_helpers import blender_job
from .queue_locks_helpers import (  # noqa: F401 - media_root is an autouse fixture
    ANIMATIONS, ids_per_statement, lock_index, make_animation, media_root, statements, stored_files,
)

pytestmark = pytest.mark.django_db


class TestWritesInSlices:
    """Issues #413, #252: SQLite's bound-parameter limit; no statement holds more than one slice of ids."""

    @pytest.mark.parametrize('action', ['pause', 'unpause', 'requeue'])
    def test_cascade_actions_write_in_slices(self, admin_client, asset, action):
        animation = make_animation(admin_client, asset)
        children = Job.objects.filter(animation=animation)
        if action == 'unpause':
            children.update(is_paused=True)
        if action == 'requeue':
            children.update(status=JobStatus.ERROR)
        with patch('workers.services.id_slices.SLICE_SIZE', 2):
            resp, sqls = statements(lambda: admin_client.post(f'{ANIMATIONS}{animation.pk}/{action}/'))
        assert resp.status_code == 200 and sum(resp.data.values()) == 3
        assert ids_per_statement(sqls) == 2

    def test_priority_writes_in_slices(self, admin_client, asset):
        animation = make_animation(admin_client, asset)
        with patch('workers.services.id_slices.SLICE_SIZE', 2):
            resp, sqls = statements(lambda: admin_client.post(
                f'{ANIMATIONS}{animation.pk}/priority/', {'priority': 2}, format='json'))
        assert resp.status_code == 200, resp.data
        assert resp.data['updated_jobs'] == 3
        assert ids_per_statement(sqls) == 2


class TestCancelAllLocks:
    """Issue #422."""

    def test_lock_query_takes_only_active_jobs(self, admin_client, asset):
        """#422: finished jobs' rows are not locked (the tile clean-up locks them)."""
        blender_job(asset, 'ActiveOne')
        done = blender_job(asset, 'FinishedOne')
        Job.objects.filter(pk=done.pk).update(status=JobStatus.DONE)
        resp, sqls = statements(lambda: admin_client.post(f'/api/projects/{asset.project.pk}/cancel_all_jobs/'))
        assert resp.data == {'canceled': 1}
        lock = sqls[lock_index(sqls, 'workers_job')]
        assert '"workers_job"."status" IN' in lock

    @pytest.mark.parametrize('renderer', ['blender', 'unreal'])
    def test_project_deleted_meanwhile_is_404(self, admin_client, asset, renderer):
        """#422: the project is gone when the lock is taken."""
        from workers.models import Project
        from workers.views.projects import ProjectViewSet
        from .unreal_helpers import unreal_project
        project = asset.project if renderer == 'blender' else unreal_project()
        stale = Project.objects.get(pk=project.pk)
        Project.objects.filter(pk=project.pk).delete()
        with patch.object(ProjectViewSet, 'get_object', return_value=stale):
            resp = admin_client.post(f'/api/projects/{project.pk}/cancel_all_jobs/')
        assert resp.status_code == 404


class TestStaleThumbnail:
    """Issue #252: a thumbnail made from the old output never lands after a requeue."""

    def test_requeue_between_making_and_writing_leaves_no_thumbnail(
            self, asset, tmp_path, django_capture_on_commit_callbacks):
        from workers.signals import handle_job_completion
        from workers.thumbnail_signals import schedule_job_thumbnail
        job = blender_job(asset)
        stored_files(job, thumbnail=False)

        def generate(_output):
            Job.objects.filter(pk=job.pk).update(output_file=None)  # the requeue, mid-generation
            return b'png-bytes'

        before = {p for p in tmp_path.rglob('*') if p.is_file()}
        with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
            schedule_job_thumbnail(Job.objects.get(pk=job.pk), generate, handle_job_completion)
        job.refresh_from_db()
        assert not job.thumbnail
        assert {p for p in tmp_path.rglob('*') if p.is_file()} == before


def test_media_answers_private_no_cache(tmp_path):
    """#252: a reused file name must be revalidated by the browser."""
    from django.test import RequestFactory
    from django.urls import resolve
    from sethlans_manager.urls import media_serve
    (tmp_path / 'f.txt').write_text('x')
    resp = media_serve(RequestFactory().get('/media/f.txt'), path='f.txt', document_root=str(tmp_path))
    assert resp.status_code == 200
    assert resp['Cache-Control'] == 'private, no-cache'
    assert resolve('/media/f.txt').func is media_serve
