# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""One worker holds a limited number of jobs at once (``services.claim_limit``)."""
import pytest

from workers.models import Job, JobStatus
from workers.services.claim_limit import MAX_HELD_JOBS, TOO_MANY_JOBS_MESSAGE

from .worker_write_race_helpers import JOBS_URL, claim, create_job

pytestmark = pytest.mark.django_db


def _held(asset, by, status, count):
    Job.objects.bulk_create([
        Job(name=f'{by.pk}-{status}-{n}', asset=asset, output_file_pattern='//r/#.png',
            blender_version=asset.project.blender_version, assigned_worker=by, status=status) for n in range(count)])


def test_a_worker_at_its_limit_claims_again_after_one_job_ends(admin_client, worker_with_token, make_worker_client, asset):
    """409 and an untouched job at the limit; finished jobs and the jobs of other workers do not count."""
    worker, client = worker_with_token
    other, _client, _token = make_worker_client('second')
    job_id = create_job(admin_client, asset, 'next')
    _held(asset, worker, JobStatus.RENDERING, MAX_HELD_JOBS)
    _held(asset, worker, JobStatus.DONE, 1)
    _held(asset, other, JobStatus.RENDERING, 1)
    before = Job.objects.values().get(pk=job_id)
    refused = client.post(f'{JOBS_URL}{job_id}/claim/', {'worker_id': worker.pk}, format='json')
    assert (refused.status_code, refused.data) == (409, {'error': TOO_MANY_JOBS_MESSAGE})
    assert Job.objects.values().get(pk=job_id) == before

    Job.objects.filter(name=f'{worker.pk}-{JobStatus.RENDERING}-0').update(status=JobStatus.DONE)
    claim(worker, client, job_id)


def test_the_claim_that_reached_the_limit_is_confirmed_when_sent_again(admin_client, worker_with_token, asset):
    """Its answer was lost (#898): the job is the worker's already and counts itself."""
    worker, client = worker_with_token
    job_id = create_job(admin_client, asset, 'last')
    _held(asset, worker, JobStatus.RENDERING, MAX_HELD_JOBS - 1)
    body = {'worker_id': worker.pk, 'claim_key': '1f' * 16}

    answers = [client.post(f'{JOBS_URL}{job_id}/claim/', body, format='json') for _twice in range(2)]

    assert [(answer.status_code, answer.data.get('claim_generation')) for answer in answers] == [(200, 1)] * 2
