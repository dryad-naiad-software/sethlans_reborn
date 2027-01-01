# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#900: only a worker's claim starts a job.  A job set to RENDERING by an admin
has no machine, so nothing would ever take it back.
"""

import pytest

from workers.models import Job, JobStatus
from workers.serializers.jobs import ONLY_A_CLAIM_STARTS

pytestmark = pytest.mark.django_db
JOBS_URL = '/api/jobs/'


@pytest.mark.parametrize('status, paused', [
    (JobStatus.QUEUED, False), (JobStatus.QUEUED, True), (JobStatus.CANCELED, False),
])
def test_900_an_admin_cannot_set_a_job_to_rendering(admin_client, asset, status, paused):
    job = Job.objects.create(name='NotByHand', asset=asset, output_file_pattern='//render/#.png', status=status,
                             is_paused=paused)
    response = admin_client.patch(f'{JOBS_URL}{job.pk}/', {'status': 'RENDERING', 'name': 'Renamed'}, format='json')
    assert (response.status_code, response.data) == (400, {'status': [ONLY_A_CLAIM_STARTS]})
    job.refresh_from_db()
    assert (job.status, job.name) == (status, 'NotByHand')


def test_900_a_job_cannot_be_created_as_rendering(admin_client, asset):
    body = {'name': 'BornRunning', 'asset_id': asset.pk, 'output_file_pattern': '//render/#.png', 'status': 'RENDERING'}
    response = admin_client.post(JOBS_URL, body, format='json')
    assert (response.status_code, response.data) == (400, {'status': [ONLY_A_CLAIM_STARTS]})
    assert not Job.objects.exists()
