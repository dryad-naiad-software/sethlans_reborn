# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a retried job goes to the end of the queue, and only a real failure moves a job back (RT-11).
"""

from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from workers.models import Asset, Job, JobFailure, Project
from workers.services.unreal_target import Target
from workers.views.stuck_jobs import requeue_or_fail

from .job_retry_helpers import JOBS, POLL, blender_job, blender_worker, fail_on, failure_rows, state
from .machine_test_helpers import kinds_worker, locked_create, render_job
from .priority_helpers import ANIMATIONS, animation_body
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import KIND, claim

pytestmark = pytest.mark.django_db


def _poll_names(client):
    resp = client.get(JOBS, POLL)
    assert resp.status_code == 200, resp.data
    return [job['name'] for job in resp.data]


def test_a_retried_frame_goes_behind_every_queued_job(admin_client, make_worker_client, project, asset,
                                                      default_version):
    """RT-11, PR-5: frame 3 fails on A; B's poll lists the rest, the other project's job, then frame 3."""
    a, a_client = blender_worker(make_worker_client, 'rt-a')
    _b, b_client = blender_worker(make_worker_client, 'rt-b')
    resp = admin_client.post(ANIMATIONS, animation_body(project, asset, start_frame=1, end_frame=6), format='json')
    assert resp.status_code == 201, resp.data
    frames = list(Job.objects.filter(animation_id=resp.data['id']).order_by('pk'))
    other_project = Project.objects.create(name='OtherProject', blender_version=default_version)
    other_asset = Asset.objects.create(name='OtherScene', project=other_project, blend_file=asset.blend_file.name)
    other = blender_job(other_asset, 'OtherProjectJob')
    before = Job.objects.get(pk=frames[2].pk)

    fail_on(a, a_client, frames[2])
    high = blender_job(asset, 'HighAfterFailure', priority=2)

    expected = [frame.name for frame in frames[:2] + frames[3:]] + [other.name, frames[2].name]
    assert _poll_names(b_client) == [high.name] + expected
    after = Job.objects.get(pk=frames[2].pk)
    assert after.submitted_at == before.submitted_at and after.queued_at > other.queued_at


class TestQueuedAtWriters:
    def test_a_new_pilot_takes_the_oldest_queued_position_of_its_key(self, worker_with_token):
        """RT-11: the pilot's ``submitted_at`` and ``queued_at`` both are the oldest ``queued_at`` of the key."""
        asset = unreal_asset()
        worker, _client = worker_with_token
        kinds_worker(worker, KIND)
        job = render_job(asset)
        old = timezone.now() - timedelta(hours=3)
        Job.objects.filter(pk=job.pk).update(queued_at=old)
        pilot = locked_create(asset, Target.of(job), worker).pilot_job
        assert (pilot.submitted_at, pilot.queued_at) == (old, old)


@pytest.fixture
def blender_pair(make_worker_client, asset):
    """A job rendering on A with an old ``queued_at``; ``(job, worker, client, old)``."""
    a, a_client = blender_worker(make_worker_client, 'rt-a')
    job = blender_job(asset)
    old = timezone.now() - timedelta(hours=5)
    Job.objects.filter(pk=job.pk).update(queued_at=old)
    assert claim(a_client, job, a).status_code == 200
    return job, a, a_client, old


class TestOnlyAFailureMovesBack:
    def _reaper(self, job, _a, _client, _admin):
        with transaction.atomic():
            requeue_or_fail(Job.objects.select_for_update().get(pk=job.pk), 'lost the machine')

    def _yield(self, job, _a, client, _admin):
        assert client.post(f'{JOBS}{job.pk}/yield-requeue/', {'reason': 'worker_shutdown'}, format='json').status_code == 200

    def _disable(self, job, a, _client, admin_client):
        assert admin_client.post(f'/api/heartbeat/{a.uuid}/disable/').status_code == 200

    def _requeue(self, job, _a, _client, admin_client):
        Job.objects.filter(pk=job.pk).update(status='ERROR', assigned_worker=None)
        assert admin_client.post(f'{JOBS}{job.pk}/requeue/').status_code == 200

    @pytest.mark.parametrize('how', ['_reaper', '_yield', '_disable', '_requeue'],
                             ids=['lost-machine', 'yield', 'disable', 'manual-requeue'])
    def test_the_job_keeps_its_place_and_no_failure_is_recorded(self, blender_pair, admin_client, how):
        """RT-11, RT-7, RT-8: ``queued_at`` is unchanged and there is no failure row."""
        job, a, client, old = blender_pair
        getattr(self, how)(job, a, client, admin_client)
        assert state(job)[0] == 'QUEUED'
        assert Job.objects.get(pk=job.pk).queued_at == old
        assert not JobFailure.objects.filter(job=job).exists() and failure_rows(job) == []
