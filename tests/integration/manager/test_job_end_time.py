# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager notes when a job ended (#858).

``started_at`` is the manager's time, so an end by the worker's clock made the difference of the two
wrong by as much as that clock was.  What a worker sends as ``completed_at`` is accepted and ignored.
"""

from datetime import timedelta

import pytest
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator

from workers.models import Job

from .job_retry_helpers import blender_job
from .worker_write_race_helpers import JOBS_URL, claim

pytestmark = pytest.mark.django_db
HOUR = timedelta(hours=1)


@pytest.fixture
def running(worker_with_token, asset):
    worker, client = worker_with_token
    job = blender_job(asset)
    claim(worker, client, job.pk)
    return job, client


def _report(client, job, clock_off, **fields):
    body = {'status': 'DONE', 'completed_at': (timezone.now() + clock_off).isoformat(), **fields}
    return client.patch(f'{JOBS_URL}{job.pk}/', body, format='json')


@pytest.mark.parametrize('clock_off', [HOUR, -HOUR], ids=['an-hour-ahead', 'an-hour-behind'])
@pytest.mark.parametrize('status', ['DONE', 'ERROR', 'CANCELED'])
def test_a_wrong_worker_clock_does_not_move_the_end(running, clock_off, status):
    """#858: done, failed (no other machine) or canceled: the end is the manager's time of the report."""
    job, client = running
    before = timezone.now()
    answer = _report(client, job, clock_off, status=status, render_time_seconds=7)
    assert answer.status_code == 200, answer.data
    job.refresh_from_db()
    assert job.status == status and before <= job.completed_at <= timezone.now()
    assert job.started_at <= job.completed_at
    assert job.render_time_seconds == 7  # a duration, measured on one machine: the worker's


def test_a_report_without_an_end_time_gets_one(running):
    """#858: the worker no longer sends one."""
    job, client = running
    assert client.patch(f'{JOBS_URL}{job.pk}/', {'status': 'DONE'}, format='json').status_code == 200
    job.refresh_from_db()
    assert job.completed_at is not None


@pytest.mark.parametrize('status', ['DONE', 'ERROR'])
def test_a_repeated_report_does_not_move_the_end(running, status):
    """#858: the second report is refused and the first end stays."""
    job, client = running
    assert _report(client, job, HOUR, status=status).status_code == 200
    ended = timezone.now() - timedelta(minutes=5)
    Job.objects.filter(pk=job.pk).update(completed_at=ended)  # the first report was a while ago
    assert _report(client, job, HOUR, status=status).status_code == 409
    job.refresh_from_db()
    assert (job.status, job.completed_at) == (status, ended)


def test_a_job_that_runs_again_gets_a_new_end(running, worker_with_token, admin_client):
    """#858: failed, requeued, claimed and finished again; no end while it waits."""
    job, client = running
    assert _report(client, job, HOUR, status='ERROR').status_code == 200
    Job.objects.filter(pk=job.pk).update(completed_at=timezone.now() - HOUR)  # it failed a while ago
    assert admin_client.post(f'{JOBS_URL}{job.pk}/requeue/').status_code == 200
    job.refresh_from_db()
    assert (job.status, job.completed_at) == ('QUEUED', None)
    claim(worker_with_token[0], client, job.pk)
    assert _report(client, job, -HOUR).status_code == 200
    job.refresh_from_db()
    assert job.status == 'DONE' and job.started_at <= job.completed_at <= timezone.now()


def test_an_end_time_does_not_end_a_running_job(running):
    """#858: accepted and ignored, also a value that is no time: a refused field would fail the render."""
    job, client = running
    for value in (timezone.now().isoformat(), 'nonsense'):
        answer = client.patch(f'{JOBS_URL}{job.pk}/', {'completed_at': value}, format='json')
        assert answer.status_code == 200, answer.data
    job.refresh_from_db()
    assert (job.status, job.completed_at) == ('RENDERING', None)


def test_an_admin_cannot_send_an_end_time_either(running, admin_client):
    """#858: an admin who ends a job by PATCH gets the manager's time too."""
    job, _client = running
    before = timezone.now()
    assert _report(admin_client, job, -HOUR, status='CANCELED').status_code == 200
    job.refresh_from_db()
    assert before <= job.completed_at <= timezone.now()


def test_the_schema_says_the_end_time_is_the_managers():
    """#858: read-only in the answer, absent from what is sent."""
    schemas = SchemaGenerator().get_schema(request=None, public=True)['components']['schemas']
    assert schemas['Job']['properties']['completed_at']['readOnly'] is True
    assert "manager's clock" in schemas['Job']['properties']['completed_at']['description']
