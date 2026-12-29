# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: ``POST /api/jobs/{id}/release/`` (Unreal foundation
FR-RT-11, FR-RT-13, FR-T-3, AC-22; ``shutdown`` is uncounted, #695, and so is
``main_memory_low``, #803).
"""

import json

import pytest
from django.test import Client
from django.utils import timezone

from workers.models import Job, JobStatus
from workers.views.job_release_actions import RELEASE_REASONS

from .unreal_helpers import unreal_asset

COUNTED_REASONS = ('dispatch_failed', 'share_unavailable', 'local_conflict', 'worker_hardware_changed')
UNCOUNTED = {'shutdown': 'Interrupted: worker_shutdown',
             'main_memory_low': 'Interrupted: the computer ran low on main memory'}

pytestmark = pytest.mark.usefixtures('holds_first_claim')


def _rendering(asset, worker, name='ReleaseJob'):
    job = Job.objects.create(name=name, asset=asset, output_file_pattern='//r/f.png')
    Job.objects.filter(pk=job.pk).update(status=JobStatus.RENDERING, assigned_worker=worker, claim_generation=1)
    return job


def _claim_again(job, worker):
    Job.objects.filter(pk=job.pk).update(status=JobStatus.RENDERING, assigned_worker=worker, claim_generation=1)


def _release(client, job_pk, reason='shutdown'):
    return client.post(f'/api/jobs/{job_pk}/release/', {'reason': reason}, format='json')


@pytest.mark.django_db
class TestRelease:

    def test_every_reason_is_covered_here(self):
        """#695: a new release reason must be sorted into counted or uncounted."""
        assert sorted(RELEASE_REASONS) == sorted((*UNCOUNTED, *COUNTED_REASONS))

    @pytest.mark.parametrize('reason', COUNTED_REASONS)
    def test_assigned_worker_requeues(self, worker_with_token, reason):
        worker, client = worker_with_token
        job = _rendering(unreal_asset(), worker)
        resp = _release(client, job.pk, reason)
        assert (resp.status_code, resp.data) == (200, {'status': 'QUEUED', 'auto_requeue_count': 1})
        job.refresh_from_db()
        assert (job.status, job.assigned_worker_id, job.started_at) == (JobStatus.QUEUED, None, None)
        assert job.error_message == f"Auto-requeued: worker released Unreal job ({reason})"

    @pytest.mark.parametrize('reason', COUNTED_REASONS)
    def test_fourth_counted_release_is_error(self, worker_with_token, reason):
        """Only a normal stop is uncounted (#695); a lost card counts as in the Blender hand-back (#247)."""
        worker, client = worker_with_token
        job = _rendering(unreal_asset(), worker)
        for count in (1, 2, 3):
            assert _release(client, job.pk, reason).data == {'status': 'QUEUED', 'auto_requeue_count': count}
            _claim_again(job, worker)
        resp = _release(client, job.pk, reason)
        assert resp.data == {'status': 'ERROR', 'auto_requeue_count': 4}
        job.refresh_from_db()
        assert (job.status, job.error_message, job.yield_requeue_count) == (
            JobStatus.ERROR, "Max auto-requeue attempts exceeded (3)", 0)

    @pytest.mark.parametrize('reason', UNCOUNTED)
    @pytest.mark.parametrize('failed_tries', [0, 3], ids=['fresh', 'at the limit'])
    def test_normal_stops_never_fail_the_job(self, worker_with_token, failed_tries, reason):
        """#695: the worker was quit, signed out or restarted; #803: or it ran low on main memory with two Unreal
        jobs. No number of these is a failed try, and the job keeps its place in the queue."""
        worker, client = worker_with_token
        job = _rendering(unreal_asset(), worker)
        Job.objects.filter(pk=job.pk).update(auto_requeue_count=failed_tries)
        queued_at = Job.objects.get(pk=job.pk).queued_at
        for stops in range(1, 6):
            Job.objects.filter(pk=job.pk).update(started_at=timezone.now())
            resp = _release(client, job.pk, reason)
            assert (resp.status_code, resp.data) == (200, {'status': 'QUEUED', 'auto_requeue_count': failed_tries})
            job.refresh_from_db()
            assert (job.status, job.assigned_worker_id, job.started_at) == (JobStatus.QUEUED, None, None)
            assert (job.auto_requeue_count, job.yield_requeue_count) == (failed_tries, stops)
            assert (job.error_message, job.queued_at) == (UNCOUNTED[reason], queued_at)
            _claim_again(job, worker)

    def test_a_normal_stop_clears_completed_at(self, worker_with_token):
        """#695: a queued job has no end time, also when the worker had set one."""
        worker, client = worker_with_token
        job = _rendering(unreal_asset(), worker)
        resp = client.patch(f'/api/jobs/{job.pk}/', {'completed_at': timezone.now().isoformat()}, format='json')
        assert resp.status_code == 200, resp.data
        job.refresh_from_db()
        assert job.completed_at is not None
        assert _release(client, job.pk).status_code == 200
        job.refresh_from_db()
        assert (job.status, job.completed_at) == (JobStatus.QUEUED, None)

    def test_repeat_after_success_is_409(self, worker_with_token):
        worker, client = worker_with_token
        job = _rendering(unreal_asset(), worker)
        assert _release(client, job.pk).status_code == 200
        resp = _release(client, job.pk)
        assert (resp.status_code, resp.data) == (409, {'error': "Job is not rendering on this worker."})

    def test_other_worker_and_non_rendering_job(self, worker_with_token, make_worker_client, asset):
        worker, _client = worker_with_token
        _other, other_client, _token = make_worker_client('release-other')
        unreal = _rendering(unreal_asset(), worker)
        blender = _rendering(asset, worker, name='ReleaseBlender')
        queued = Job.objects.create(name='Queued', asset=unreal.asset, output_file_pattern='//r/q.png')
        for job in (unreal, blender, queued):
            resp = _release(other_client, job.pk)
            assert (resp.status_code, resp.data) == (409, {'error': "Job is not rendering on this worker."})
        unreal.refresh_from_db()
        assert unreal.status == JobStatus.RENDERING

    def test_blender_release_is_unsupported(self, worker_with_token, asset):
        worker, client = worker_with_token
        job = _rendering(asset, worker)
        resp = _release(client, job.pk)
        assert (resp.status_code, resp.data) == (409, {'error': "Release is not supported for this renderer."})
        assert Job.objects.get(pk=job.pk).status == JobStatus.RENDERING

    @pytest.mark.parametrize('reason', ['reassigned_abort', 'other', 'hardware_changed', 'worker_shutdown', ''])
    def test_bad_reason(self, worker_with_token, reason):
        worker, client = worker_with_token
        job = _rendering(unreal_asset(), worker)
        resp = _release(client, job.pk, reason)
        assert resp.status_code == 400
        assert list(resp.data) == ['reason']
        if reason:
            assert resp.data['reason'] == [f'"{reason}" is not a valid choice.']

    @pytest.mark.parametrize('pk', [999999, 'abc'])
    def test_missing_job(self, worker_with_token, pk):
        _worker, client = worker_with_token
        resp = _release(client, pk)
        assert (resp.status_code, resp.data) == (404, {'error': "Job not found."})

    def test_admin_is_refused(self, admin_client, worker_with_token):
        worker, _client = worker_with_token
        job = _rendering(unreal_asset(), worker)
        assert _release(admin_client, job.pk).status_code == 403


@pytest.mark.django_db
def test_openapi_release_reason_enum():
    resp = Client().get('/api/schema/?format=json', HTTP_ACCEPT='application/json')
    assert resp.status_code == 200
    enum = json.loads(resp.content.decode('utf-8'))['components']['schemas']['JobReleaseReasonEnum']['enum']
    assert enum == list(RELEASE_REASONS)
    assert 'worker_hardware_changed' in enum
