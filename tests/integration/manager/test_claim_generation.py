# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker's write names the claim it speaks for (issue #224, ABA).

A job requeued and claimed again, by the same worker or another, has a new
``claim_generation``; a late write from the earlier attempt gets 409 and
changes nothing.
"""

import pytest

from workers.models import Job, JobStatus, Worker

from .claim_client import CLAIM_META as META
from .worker_write_race_helpers import JOBS_URL, create_claimed_job, create_job, png_upload, requeue_job


@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def _claim(client, worker, job_id):
    resp = client.post(f'{JOBS_URL}{job_id}/claim/', data={'worker_id': worker.pk}, format='json')
    assert resp.status_code == 200, resp.data
    return resp.data['claim_generation']


def _writes(client, job_id, generation):
    """Every Blender worker write, sent with the claim ``generation`` (``None``: no header)."""
    client.defaults.pop(META, None)
    headers = {} if generation is None else {META: str(generation)}
    base = f'{JOBS_URL}{job_id}/'
    return {
        'status': lambda: client.patch(base, {'status': 'DONE'}, format='json', **headers),
        'upload': lambda: client.post(base + 'upload_output/', {'output_file': png_upload()},
                                      format='multipart', **headers),
        'yield': lambda: client.post(base + 'yield-requeue/', {'reason': 'manual_override'},
                                     format='json', **headers),
    }


# Every write reads the header the same way, so the unusable values are tried on one of them.
STALE_WRITES = {
    'status-earlier-claim': ('status', 1), 'status-no-header': ('status', None), 'status-text': ('status', 'abc'),
    'status-negative': ('status', '-1'), 'status-empty': ('status', ''), 'status-too-long': ('status', '9999999999'),
    'upload-earlier-claim': ('upload', 1), 'upload-no-header': ('upload', None),
    'yield-earlier-claim': ('yield', 1), 'yield-no-header': ('yield', None),
}


@pytest.mark.django_db
@pytest.mark.parametrize('write, stale', list(STALE_WRITES.values()), ids=list(STALE_WRITES))
def test_same_worker_reclaim_refuses_the_old_attempts_write(
    media_root, admin_client, worker_with_token, asset, write, stale,
):
    """#224: the reaper requeues, the same worker claims again, the old attempt writes late."""
    worker, client = worker_with_token
    job_id = create_job(admin_client, asset, 'AbaSameWorker')
    assert _claim(client, worker, job_id) == 1
    requeue_job(job_id)()
    assert _claim(client, worker, job_id) == 2

    resp = _writes(client, job_id, stale)[write]()

    assert resp.status_code == 409, resp.data
    job = Job.objects.get(pk=job_id)
    assert (job.status, job.assigned_worker_id, bool(job.output_file)) == (JobStatus.RENDERING, worker.pk, False)
    current = _writes(client, job_id, 2)[write]()
    assert current.status_code == 200, current.data


@pytest.mark.django_db
def test_claim_by_another_worker_refuses_the_first_workers_write(
    admin_client, worker_with_token, second_worker_client, asset,
):
    """#224: after another machine claimed the job, the first one's late report is refused."""
    worker, client = worker_with_token
    other, other_client = second_worker_client
    job_id = create_claimed_job(admin_client, worker, client, asset, 'AbaOtherWorker')
    requeue_job(job_id)()
    generation = _claim(other_client, other, job_id)

    resp = _writes(client, job_id, 1)['status']()

    assert resp.status_code == 409, resp.data
    assert generation == 2
    assert Job.objects.get(pk=job_id).assigned_worker_id == other.pk


@pytest.fixture
def second_worker_client(db):
    from django.contrib.auth import get_user_model
    from rest_framework.authtoken.models import Token
    from rest_framework.test import APIClient

    user = get_user_model().objects.create_user(username='worker_abaother')
    worker = Worker.objects.create(hostname='abaother', user=user, is_active=True, approval='accepted',
                                   available_tools={'blender': ['4.2.19']})
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')
    return worker, client


@pytest.mark.django_db
def test_a_job_rendering_from_before_the_counter_refuses_a_missing_header(
    admin_client, worker_with_token, asset,
):
    """#224: a row still at 0 is not matched by a write that names no claim."""
    worker, client = worker_with_token
    job_id = create_job(admin_client, asset, 'AbaOldRow')
    Job.objects.filter(pk=job_id).update(status=JobStatus.RENDERING, assigned_worker=worker)

    resp = _writes(client, job_id, None)['status']()

    assert resp.status_code == 409, resp.data
    assert Job.objects.get(pk=job_id).status == JobStatus.RENDERING
