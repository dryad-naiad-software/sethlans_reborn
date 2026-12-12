# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: Disable and Remove (WM-ADM-3, WM-ADM-4, WM-ADM-5).

Disable commits its conditional update first, takes the cutoff and then
requeues each RENDERING job uncounted in its own transaction; Remove does
the same, then locks, requeues what is left, decides the user's reuse before
the delete and deletes.  The ``pre_delete`` handler covers any other delete.
"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.authtoken.models import Token

from workers.constants_worker import TAKEN_BACK_DISABLED, TAKEN_BACK_REMOVED
from workers.models import Job, JobStatus, Worker
from workers.services import worker_reconcile

from .token_admin_helpers import HEARTBEAT_URL

User = get_user_model()
pytestmark = pytest.mark.django_db


def _url(worker, action=''):
    return f'{HEARTBEAT_URL}{worker.uuid}/{action + "/" if action else ""}'


@pytest.fixture
def worker(make_worker_client):
    worker, _client, _token = make_worker_client('dr-host')
    return worker


@pytest.fixture
def rendering(asset, worker):
    """A job RENDERING on ``worker`` with counters set, so a count would show."""
    return _render(asset, worker, 'Mid', auto_requeue_count=1, yield_requeue_count=2)


def _render(asset, worker, name, **fields):
    return Job.objects.create(
        name=name, asset=asset, output_file_pattern='//render/#.png', status=JobStatus.RENDERING,
        assigned_worker=worker, started_at=timezone.now() - timedelta(minutes=5), **fields,
    )


class TestDisable:
    def test_the_running_job_goes_back_uncounted(self, admin_client, worker, rendering, admin_user):
        """WM-ADM-3: QUEUED, unassigned, the take-back message, neither counter raised."""
        response = admin_client.post(_url(worker, 'disable'))

        assert response.status_code == 200
        assert response.json()['status'] == 'DISABLED'
        rendering.refresh_from_db()
        assert (rendering.status, rendering.assigned_worker_id, rendering.started_at) == (JobStatus.QUEUED, None, None)
        assert rendering.error_message == TAKEN_BACK_DISABLED
        assert (rendering.auto_requeue_count, rendering.yield_requeue_count) == (1, 2)
        worker.refresh_from_db()
        assert (worker.disabled_by, worker.disabled_at is not None) == (admin_user, True)

    def test_every_renderer_and_only_this_worker_is_taken_back(self, admin_client, worker, asset, make_worker_client):
        """WM-ADM-3: an Unreal job goes too; another worker's job stays."""
        unreal = _render(asset, worker, 'UnrealJob', renderer='UNREAL')
        other, _client, _token = make_worker_client('other-host')
        theirs = _render(asset, other, 'Theirs')

        admin_client.post(_url(worker, 'disable'))

        unreal.refresh_from_db()
        theirs.refresh_from_db()
        assert unreal.status == JobStatus.QUEUED
        assert (theirs.status, theirs.assigned_worker_id) == (JobStatus.RENDERING, other.pk)

    def test_a_job_claimed_after_the_cutoff_is_left_alone(self, worker, asset):
        """WM-ADM-3: a job that started at or after the cutoff is not this Disable's to take back."""
        job = _render(asset, worker, 'Late')
        cutoff = timezone.now() - timedelta(minutes=10)  # before the job started

        requeued, skipped = worker_reconcile.take_back_jobs(worker, cutoff, TAKEN_BACK_DISABLED)

        assert (requeued, skipped) == (0, 0)
        job.refresh_from_db()
        assert job.status == JobStatus.RENDERING

    def test_disabling_twice_is_200_and_keeps_the_first_time(self, admin_client, worker):
        """WM-ADM-3: disabling twice is 200 and keeps the first disabled_at."""
        admin_client.post(_url(worker, 'disable'))
        worker.refresh_from_db()
        first = worker.disabled_at

        assert admin_client.post(_url(worker, 'disable')).status_code == 200

        worker.refresh_from_db()
        assert worker.disabled_at == first

    def test_a_pending_worker_can_be_disabled(self, admin_client, worker):
        """WM-ADM-2: Disable works on pending and accepted workers."""
        Worker.objects.filter(pk=worker.pk).update(approval='pending')

        assert admin_client.post(_url(worker, 'disable')).json()['status'] == 'PENDING'

        worker.refresh_from_db()
        assert worker.disabled_at is not None

    def test_enable_clears_it(self, admin_client, worker):
        """WM-ADM-3: Enable clears the disabled state."""
        admin_client.post(_url(worker, 'disable'))

        body = admin_client.post(_url(worker, 'enable')).json()

        assert (body['disabled'], body['disabled_at'], body['disabled_by']) == (False, None, None)


class TestRemove:
    def test_remove_leaves_no_rendering_job_and_deletes_the_plain_worker_user(self, admin_client, worker, rendering):
        """WM-ADM-4: 204, the job requeued uncounted, the worker and its user gone, a second DELETE 404."""
        user_id = worker.user_id

        response = admin_client.delete(_url(worker))

        assert response.status_code == 204
        assert not Worker.objects.filter(pk=worker.pk).exists()
        assert not User.objects.filter(pk=user_id).exists()
        rendering.refresh_from_db()
        assert (rendering.status, rendering.assigned_worker_id) == (JobStatus.QUEUED, None)
        assert rendering.error_message == TAKEN_BACK_REMOVED
        assert (rendering.auto_requeue_count, rendering.yield_requeue_count) == (1, 2)
        assert admin_client.delete(_url(worker)).status_code == 404

    def test_a_staff_user_is_kept_and_only_its_tokens_go(self, admin_client, worker):
        """WM-ADM-4: the reuse decision is made before the delete; a staff user is never deleted."""
        user = worker.user
        User.objects.filter(pk=user.pk).update(is_staff=True)

        assert admin_client.delete(_url(worker)).status_code == 204

        assert User.objects.filter(pk=user.pk).exists()
        assert not Token.objects.filter(user_id=user.pk).exists()

    def test_the_removed_worker_cannot_authenticate(self, admin_client, worker, make_worker_client):
        """WM-ADM-4: its requests fail authentication afterwards (WM-PA-5)."""
        _worker, client, _token = make_worker_client('gone-host')

        admin_client.delete(_url(_worker))

        assert client.post(HEARTBEAT_URL, {'hostname': 'gone-host'}, format='json').status_code == 401

    def test_a_direct_delete_still_leaves_no_rendering_job(self, worker, rendering):
        """WM-ADM-4: the ``pre_delete`` handler requeues any job still RENDERING, uncounted."""
        worker.delete()

        rendering.refresh_from_db()
        assert (rendering.status, rendering.assigned_worker_id) == (JobStatus.QUEUED, None)
        assert rendering.error_message == TAKEN_BACK_REMOVED
        assert (rendering.auto_requeue_count, rendering.yield_requeue_count) == (1, 2)
