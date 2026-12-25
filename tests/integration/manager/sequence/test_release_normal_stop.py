# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A normal stop of the worker is no failed try for the jobs behind a sequence, a shot discovery and a memory test
(#695): the job is queued again, also with its failed tries at the limit, and its parent follows.
"""
import pytest

from workers.models import Job

from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import JOBS, claim, claimed_pilot
from .sequence_helpers import claimed_shots_job
from .sound_helpers import claimed_audio
from .submission_helpers import claimed_piece

AT_LIMIT = 3


@pytest.fixture
def asset(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return unreal_asset()


def _stop_twice(client, job, worker, capture):
    """Release ``job`` for a normal stop, claim it again and release it once more."""
    Job.objects.filter(pk=job.pk).update(auto_requeue_count=AT_LIMIT)
    for stops in (1, 2):
        with capture(execute=True):
            resp = client.post(f'{JOBS}{job.pk}/release/', {'reason': 'shutdown'}, format='json')
        assert (resp.status_code, resp.data) == (200, {'status': 'QUEUED', 'auto_requeue_count': AT_LIMIT})
        job.refresh_from_db()
        assert (job.status, job.auto_requeue_count, job.yield_requeue_count) == ('QUEUED', AT_LIMIT, stops)
        if stops == 1:
            assert claim(client, job, worker).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize('claimed', [claimed_piece, claimed_audio], ids=['piece', 'audio'])
def test_the_sequence_goes_on(admin_client, asset, worker_with_token, django_capture_on_commit_callbacks, claimed):
    worker, client = worker_with_token
    submission, job = claimed(admin_client, asset, worker, client)
    _stop_twice(client, job, worker, django_capture_on_commit_callbacks)
    submission.refresh_from_db()
    assert (submission.status, submission.error_message) == ('QUEUED', '')
    assert not submission.shots.filter(status='ERROR').exists()
    assert claim(client, job, worker).status_code == 200
    submission.refresh_from_db()
    assert submission.status == 'RENDERING'


@pytest.mark.django_db
def test_the_discovery_goes_on(admin_client, asset, worker_with_token, django_capture_on_commit_callbacks):
    worker, client = worker_with_token
    discovery, job = claimed_shots_job(admin_client, asset, worker, client)
    _stop_twice(client, job, worker, django_capture_on_commit_callbacks)
    discovery.refresh_from_db()
    assert (discovery.status, discovery.error_message) == ('QUEUED', '')


@pytest.mark.django_db
def test_the_memory_test_goes_on(admin_client, asset, worker_with_token, django_capture_on_commit_callbacks):
    worker, client = worker_with_token
    pilot = claimed_pilot(admin_client, asset, worker, client)
    _stop_twice(client, pilot, worker, django_capture_on_commit_callbacks)
    [key] = admin_client.get(f'/api/projects/{asset.project_id}/').data['unreal_measurement']['keys']
    [row] = key['machines']
    assert row['state'] == 'testing', row  # still open, not failed
    assert pilot.target_worker_id == worker.pk
