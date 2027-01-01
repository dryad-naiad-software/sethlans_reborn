# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#900: a claim looks at the farm-wide pause of the queue, as the poll does."""

import pytest

from workers.models import Job, JobStatus, QueueSetting

from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import measure_key, ready_worker

pytestmark = pytest.mark.django_db
JOBS_URL = '/api/jobs/'
QUEUE_URL = '/api/queue-settings/'
PAUSED = {'error': "The queue is paused and no job can be claimed."}


def test_900_a_job_polled_before_the_pause_is_not_claimed_after_it(admin_client, worker_with_token, asset):
    """Poll, pause, claim: 409 and an unchanged job; after the resume the same claim starts it."""
    worker, client = worker_with_token
    job = Job.objects.create(name='BeforePause', asset=asset, output_file_pattern='//render/#.png')
    poll = {'status': 'QUEUED', 'assigned_worker__isnull': 'True', 'available_versions': '4.2.19'}
    assert [row['id'] for row in client.get(JOBS_URL, poll).data] == [job.pk]
    admin_client.post(f'{QUEUE_URL}pause/')
    response = client.post(f'{JOBS_URL}{job.pk}/claim/', {'worker_id': worker.pk}, format='json')
    assert (response.status_code, response.data) == (409, PAUSED)
    job.refresh_from_db()
    assert (job.status, job.assigned_worker_id, job.claim_generation) == (JobStatus.QUEUED, None, 0)
    admin_client.post(f'{QUEUE_URL}resume/')
    response = client.post(f'{JOBS_URL}{job.pk}/claim/', {'worker_id': worker.pk}, format='json')
    assert response.status_code == 200 and response.data['status'] == JobStatus.RENDERING


def test_900_the_pause_does_not_refuse_the_repeat_of_a_claim_that_was_made(worker_with_token):
    """A job already started goes on during a pause, so the worker whose answer was lost still gets its 200."""
    worker, client = worker_with_token
    ready_worker(worker)
    job = Job.objects.create(name='LostAnswer', asset=unreal_asset(), output_file_pattern='//r/u.png')
    measure_key(job, worker=worker)
    sent = {'worker_id': worker.pk, 'claim_key': 'a' * 32}  # the worker repeats a claim with its key (#898)
    assert client.post(f'{JOBS_URL}{job.pk}/claim/', sent, format='json').status_code == 200
    QueueSetting.objects.update_or_create(pk=1, defaults={'queue_paused': True})
    assert client.post(f'{JOBS_URL}{job.pk}/claim/', sent, format='json').status_code == 200
    job.refresh_from_db()
    assert (job.status, job.claim_generation) == (JobStatus.RENDERING, 1)
