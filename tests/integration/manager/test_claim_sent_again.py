# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A claim whose answer came late is sent again and confirmed, for both renderers (#898)."""

import pytest

from workers.models import Job, JobStatus, RenderRecord

from .unreal_helpers import SHARE, caps, set_share, unreal_asset
from .unreal_pilot_helpers import live_card, measure_key

pytestmark = pytest.mark.django_db
KEY, OTHER_KEY = '1f' * 16, '2e' * 16


@pytest.fixture(params=['blender', 'unreal'])
def job(request, asset, worker_with_token):
    """A queued job that the worker may take."""
    if request.param == 'blender':
        return Job.objects.create(name='Again', asset=asset, output_file_pattern='//r/b.png')
    worker = worker_with_token[0]
    job = Job.objects.create(name='Again', asset=unreal_asset(), output_file_pattern='//r/u.png')
    measure_key(job, worker=worker)
    set_share(SHARE)
    worker.unreal_capabilities = caps()
    worker.save(update_fields=['unreal_capabilities'])
    live_card(worker)
    return job


def _claim(client, worker, job, **body):
    return client.post(f'/api/jobs/{job.pk}/claim/', {'worker_id': worker.pk, **body}, format='json')


def _row(job):
    return Job.objects.values().get(pk=job.pk)


def test_the_same_claim_is_confirmed_and_changes_nothing(worker_with_token, job):
    """#898: one claim, one number and no line in the history, however often it is sent."""
    worker, client = worker_with_token
    first = _claim(client, worker, job, claim_key=KEY)
    row = _row(job)

    again = _claim(client, worker, job, claim_key=KEY)

    assert (first.status_code, again.status_code) == (200, 200), again.data
    assert (again.data['status'], again.data['claim_generation']) == (JobStatus.RENDERING, 1)
    assert 'claim_key' not in again.data
    assert _row(job) == row
    assert not RenderRecord.objects.exists()


@pytest.mark.parametrize('first, second', [
    ({'claim_key': KEY}, {'claim_key': OTHER_KEY}), ({}, {}), ({'claim_key': ['x']}, {'claim_key': ['x']}),
], ids=['another-key', 'no-key', 'unusable-key'])
def test_a_second_process_of_the_worker_does_not_get_the_job(worker_with_token, job, first, second):
    """#898: two processes with one identity ask for the same job; only one renders it."""
    worker, client = worker_with_token
    assert _claim(client, worker, job, **first).status_code == 200
    row = _row(job)

    answer = _claim(client, worker, job, **second)

    assert (answer.status_code, answer.data) == (409, {'error': "Job is not available for claiming."})
    assert _row(job) == row


def test_another_machine_does_not_get_the_job_with_the_same_key(worker_with_token, make_worker_client, job):
    """#898: the key counts only together with the machine that holds the job."""
    worker, client = worker_with_token
    assert _claim(client, worker, job, claim_key=KEY).status_code == 200
    other, other_client, _token = make_worker_client('other-machine')

    assert _claim(other_client, other, job, claim_key=KEY).status_code == 409
    assert _row(job)['assigned_worker_id'] == worker.pk


def test_a_claim_after_a_requeue_is_a_new_one(worker_with_token, job):
    """#898: the key of the earlier try confirms nothing once the job was claimed anew."""
    worker, client = worker_with_token
    _claim(client, worker, job, claim_key=KEY)
    Job.objects.filter(pk=job.pk).update(status=JobStatus.QUEUED, assigned_worker=None, started_at=None)

    assert _claim(client, worker, job, claim_key=OTHER_KEY).data['claim_generation'] == 2
    assert _claim(client, worker, job, claim_key=KEY).status_code == 409
