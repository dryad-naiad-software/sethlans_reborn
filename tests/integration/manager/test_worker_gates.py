# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the gates (WM-GATE-1..5).

The table of WM-GATE-1 is one test per row, for a worker waiting for approval
and for a disabled one; the claim's in-lock Worker check (WM-GATE-2), the
write actions after a take-back (WM-GATE-3) and a heartbeat that races a
Remove (WM-GATE-4) follow.
"""

from unittest import mock

import pytest
from django.utils import timezone

from workers.models import Job, JobStatus, Worker
from workers.views import job_worker_actions

JOBS_URL = '/api/jobs/'
POLL = {'status': 'QUEUED', 'assigned_worker__isnull': 'true', 'available_versions': '4.2.19'}
PENDING_MESSAGE = 'This worker is waiting for approval.'
DISABLED_MESSAGE = 'This machine is turned off for Sethlans.'

pytestmark = pytest.mark.django_db


def _set_state(worker, state):
    """Put the worker in ``state``: ``pending`` or ``disabled`` (accepted otherwise)."""
    if state == 'pending':
        Worker.objects.filter(pk=worker.pk).update(approval='pending')
    elif state == 'disabled':
        Worker.objects.filter(pk=worker.pk).update(disabled_at=timezone.now())


@pytest.fixture
def make_job(asset):
    def _make(name='GateJob', **fields):
        return Job.objects.create(name=name, asset=asset, output_file_pattern='//render/#.png', **fields)
    return _make


@pytest.fixture(params=['pending', 'disabled'])
def gated(request, worker_with_token):
    """``(state, worker, client)`` for a worker waiting for approval and for a disabled one."""
    worker, client = worker_with_token
    _set_state(worker, request.param)
    return request.param, worker, client


def _forbidden_only_when_pending(state, response, allowed=(200,)):
    """Pending is 403; a disabled worker is let through (any answer but 403 or 401)."""
    if state == 'pending':
        assert response.status_code == 403, response.content
    else:
        assert response.status_code in allowed, response.content


class TestPoll:
    def test_poll_is_an_empty_list(self, gated, make_job):
        """WM-GATE-1: ``GET jobs/`` as a poll answers 200 [] for a pending or disabled worker."""
        _state, _worker, client = gated
        make_job()

        response = client.get(JOBS_URL, POLL)

        assert response.status_code == 200
        assert response.json() == []

    def test_an_eligible_worker_still_sees_the_job(self, worker_with_token, make_job):
        """WM-GATE-1: the gate changes nothing for an accepted, enabled worker."""
        _worker, client = worker_with_token
        make_job()

        assert [job['name'] for job in client.get(JOBS_URL, POLL).json()] == ['GateJob']


class TestClaim:
    def test_claim_is_refused_with_the_states_message(self, gated, make_job):
        """WM-GATE-1, WM-GATE-2: the claim answers 409 with the state's sentence and takes nothing."""
        state, worker, client = gated
        job = make_job()

        response = client.post(f'{JOBS_URL}{job.pk}/claim/', {'worker_id': worker.pk}, format='json')

        assert response.status_code == 409
        assert response.json()['error'] == (PENDING_MESSAGE if state == 'pending' else DISABLED_MESSAGE)
        job.refresh_from_db()
        assert (job.status, job.assigned_worker_id) == (JobStatus.QUEUED, None)

    def test_a_disable_committed_after_the_early_read_is_refused_in_the_lock(self, worker_with_token, make_job):
        """WM-GATE-2: the claim re-reads its Worker row under the lock, after the Job row.

        The Disable commits between the claim's unlocked read of the worker and the lock;
        the in-lock check is the one that counts.
        """
        worker, client = worker_with_token
        job = make_job()
        real = job_worker_actions._claiming_worker

        def disable_after_the_early_read(request):
            result = real(request)
            _set_state(worker, 'disabled')
            return result

        with mock.patch.object(job_worker_actions, '_claiming_worker', disable_after_the_early_read):
            response = client.post(f'{JOBS_URL}{job.pk}/claim/', {'worker_id': worker.pk}, format='json')

        assert response.status_code == 409
        assert response.json()['error'] == DISABLED_MESSAGE
        job.refresh_from_db()
        assert job.status == JobStatus.QUEUED

    def test_the_worker_row_is_locked_after_the_job_row(self, worker_with_token, make_job):
        """WM-GATE-2: the order is Job, then Worker (``worker_locks``)."""
        worker, client = worker_with_token
        job = make_job()
        order = []
        real = job_worker_actions.lock_own_rows

        def spy(queryset, *related, **kwargs):
            order.append(queryset.model.__name__)
            return real(queryset, *related, **kwargs)

        with mock.patch.object(job_worker_actions, 'lock_own_rows', spy):
            assert client.post(f'{JOBS_URL}{job.pk}/claim/', {'worker_id': worker.pk}, format='json').status_code == 200

        assert order == ['Job', 'Worker']


class TestReads:
    def test_job_list_that_is_not_a_poll(self, gated, make_job):
        """WM-GATE-1: ``GET jobs/`` without poll parameters is 403 pending, allowed disabled."""
        state, _worker, client = gated
        make_job()
        _forbidden_only_when_pending(state, client.get(JOBS_URL))

    def test_job_retrieve_keeps_the_stop_path_open(self, gated, make_job):
        """WM-GATE-1, WM-ADM-5: ``GET jobs/<id>/`` is 403 pending but allowed disabled."""
        state, _worker, client = gated
        job = make_job()
        _forbidden_only_when_pending(state, client.get(f'{JOBS_URL}{job.pk}/'))

    def test_assets_list_and_retrieve(self, gated, asset):
        """WM-GATE-1: ``assets/`` list and retrieve."""
        state, _worker, client = gated
        _forbidden_only_when_pending(state, client.get('/api/assets/'))
        _forbidden_only_when_pending(state, client.get(f'/api/assets/{asset.pk}/'))

    def test_asset_scene(self, gated, asset):
        """WM-GATE-1: ``assets/<id>/scene/`` is 403 pending; a disabled worker gets the usual 404 (no RENDERING job)."""
        state, _worker, client = gated
        _forbidden_only_when_pending(state, client.get(f'/api/assets/{asset.pk}/scene/'), allowed=(404,))

    def test_blender_builds(self, gated):
        """WM-GATE-1: ``blender-builds/...`` is 403 pending, allowed disabled."""
        state, _worker, client = gated
        response = client.get('/api/blender-builds/4.2.19/linux-x64/')
        _forbidden_only_when_pending(state, response, allowed=(200, 202, 404))

    def test_supported_versions(self, gated, default_version):
        """WM-GATE-1: ``supported-versions/`` shares the asset class and follows it."""
        state, _worker, client = gated
        _forbidden_only_when_pending(state, client.get('/api/supported-versions/'))

    def test_manager_defaults(self, gated, default_version):
        """WM-GATE-1: ``manager-defaults/`` is 403 pending, allowed disabled."""
        state, _worker, client = gated
        _forbidden_only_when_pending(state, client.get('/api/manager-defaults/'))

    def test_ffmpeg_status_for_a_worker_and_an_admin(self, gated, admin_client):
        """WM-GATE-1: ``ffmpeg-status/`` is 403 pending, allowed disabled, and an admin session still reads it."""
        state, _worker, client = gated
        _forbidden_only_when_pending(state, client.get('/api/ffmpeg-status/'))
        assert admin_client.get('/api/ffmpeg-status/').status_code == 200


class TestWritesAndHeartbeat:
    def test_job_writes_answer_not_assigned(self, gated, make_job):
        """WM-GATE-1: a worker without a job gets the usual 409 on every write action."""
        _state, worker, client = gated
        job = make_job()
        Job.objects.filter(pk=job.pk).update(status=JobStatus.RENDERING, assigned_worker=None)
        url = f'{JOBS_URL}{job.pk}/'
        assert client.patch(url, {'status': 'DONE'}, format='json').status_code == 409
        assert client.post(f'{url}yield-requeue/', {'reason': 'shutdown'}, format='json').status_code == 409
        assert client.post(f'{url}release/', {'reason': 'shutdown'}, format='json').status_code == 409

    def test_heartbeat_yield_event_and_auth_user_stay_open(self, gated):
        """WM-GATE-1, WM-GATE-4: a heartbeat, its own yield event and ``auth/user/`` work for both."""
        _state, worker, client = gated
        assert client.post('/api/heartbeat/', {'hostname': worker.hostname}, format='json').status_code == 200
        assert client.get('/api/auth/user/').status_code == 200
        response = client.post(
            f'/api/heartbeat/{worker.uuid}/yield-event/',
            {'reason': 'artist_return_gpu_contention', 'grace_outcome': 'finished', 'progress_at_yield': 0.5},
            format='json',
        )
        assert response.status_code == 201

    def test_the_heartbeat_answer_carries_the_state(self, gated):
        """WM-GATE-4: the answer names the approval, the disabled flag and the verify code."""
        state, worker, client = gated

        body = client.post('/api/heartbeat/', {'hostname': worker.hostname}, format='json').json()

        assert body['approval'] == ('pending' if state == 'pending' else 'accepted')
        assert body['disabled'] is (state == 'disabled')
        assert 'verify_code' in body


class TestAfterATakeBack:
    """WM-GATE-3: the worker write actions already answer 409 once the job was taken back."""

    @pytest.fixture
    def taken_back(self, worker_with_token, admin_client, make_job):
        worker, client = worker_with_token
        job = make_job()
        assert client.post(f'{JOBS_URL}{job.pk}/claim/', {'worker_id': worker.pk}, format='json').status_code == 200
        assert admin_client.post(f'/api/heartbeat/{worker.uuid}/disable/').status_code == 200
        job.refresh_from_db()
        assert job.status == JobStatus.QUEUED
        return worker, client, job

    def test_patch_is_409(self, taken_back):
        _worker, client, job = taken_back
        assert client.patch(f'{JOBS_URL}{job.pk}/', {'status': 'DONE'}, format='json').status_code == 409

    def test_yield_requeue_is_409(self, taken_back):
        _worker, client, job = taken_back
        assert client.post(f'{JOBS_URL}{job.pk}/yield-requeue/', {'reason': 'shutdown'}, format='json').status_code == 409

    def test_release_is_409(self, taken_back):
        _worker, client, job = taken_back
        assert client.post(f'{JOBS_URL}{job.pk}/release/', {'reason': 'shutdown'}, format='json').status_code == 409

    def test_upload_output_is_409(self, taken_back):
        from django.core.files.uploadedfile import SimpleUploadedFile
        _worker, client, job = taken_back
        png = SimpleUploadedFile('out.png', b'\x89PNG\r\n\x1a\n' + b'\x00' * 32, content_type='image/png')
        assert client.post(f'{JOBS_URL}{job.pk}/upload_output/', {'output_file': png}, format='multipart').status_code == 409

    def test_the_stop_path_still_reads_the_job(self, taken_back):
        """WM-ADM-5: a disabled worker keeps ``GET jobs/<id>/`` and sees the job is no longer its own."""
        _worker, client, job = taken_back
        response = client.get(f'{JOBS_URL}{job.pk}/')
        assert response.status_code == 200
        assert response.json()['assigned_worker'] is None
