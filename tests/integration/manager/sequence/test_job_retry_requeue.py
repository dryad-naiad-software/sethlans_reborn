# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: every manual requeue starts fresh (RT-7).

A job, a cascade, a shot rerender and a sound retry delete the failure rows of exactly the jobs they re-queue, so
the machine that failed a job can take it again.
"""

import pytest

from workers.models import Job, JobFailure

from ..job_retry_helpers import JOBS, blender_job, blender_worker, fail_on, failure_rows, patch_error, state
from ..priority_helpers import ANIMATIONS, animation_body
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import claim
from .build_helpers import finish_pieces, version
from .sound_helpers import claimed_audio
from .submission_helpers import SUBMISSIONS, pieces_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def unreal(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return unreal_asset()


def test_job_requeue_clears_its_rows_and_the_machine_can_claim_again(admin_client, make_worker_client, asset):
    """RT-7, AC-6: the manual requeue of a job that failed on A and C lets A claim it again."""
    a, a_client = blender_worker(make_worker_client, 'rt-a')
    c, c_client = blender_worker(make_worker_client, 'rt-c')
    job = blender_job(asset)
    fail_on(a, a_client, job)
    fail_on(c, c_client, job)
    assert state(job)[0] == 'ERROR' and len(failure_rows(job)) == 2

    assert admin_client.post(f'{JOBS}{job.pk}/requeue/').status_code == 200

    assert failure_rows(job) == []
    assert claim(a_client, job, a).status_code == 200


def test_cascade_requeue_clears_only_the_requeued_children(admin_client, make_worker_client, project, asset):
    """RT-7: the animation's ERROR frames lose their rows; a DONE frame keeps its own."""
    a, _client = blender_worker(make_worker_client, 'rt-a')
    resp = admin_client.post(ANIMATIONS, animation_body(project, asset, start_frame=1, end_frame=3), format='json')
    assert resp.status_code == 201, resp.data
    failed, done, other = list(Job.objects.filter(animation_id=resp.data['id']).order_by('pk'))
    Job.objects.filter(pk=failed.pk).update(status='ERROR')
    Job.objects.filter(pk=done.pk).update(status='DONE')
    for job in (failed, done, other):
        JobFailure.objects.create(job=job, worker=a, worker_name=a.name)

    assert admin_client.post(f'{ANIMATIONS}{resp.data["id"]}/requeue/').data == {'requeued': 1}

    assert [bool(failure_rows(job)) for job in (failed, done, other)] == [False, True, True]


def test_rerender_shot_clears_the_rows_of_the_pieces_it_requeues(admin_client, unreal, worker_with_token):
    """RT-7: ``shots/<index>/rerender/``."""
    worker, client = worker_with_token
    submission = version(admin_client, unreal, worker, client, sound=False)
    finish_pieces(client, worker, submission, fail_last=True)
    last = pieces_of(submission)[-1]
    JobFailure.objects.create(job=last, worker=worker, worker_name=worker.name)
    first = pieces_of(submission)[0]
    JobFailure.objects.create(job=first, worker=worker, worker_name=worker.name)

    assert admin_client.post(f'{SUBMISSIONS}{submission.pk}/shots/3/rerender/').status_code == 200

    assert (failure_rows(last), bool(failure_rows(first))) == ([], True)
    assert claim(client, last, worker).status_code == 200


def test_retry_sound_clears_the_rows_of_the_audio_jobs(admin_client, unreal, worker_with_token):
    """RT-7: ``retry-sound/``; the failed machine can take the sound job again."""
    worker, client = worker_with_token
    submission, audio = claimed_audio(admin_client, unreal, worker, client)
    assert patch_error(client, audio, 'Audio streaming fault.').status_code == 200
    assert failure_rows(audio) == [(worker.name, 'machine')]

    assert admin_client.post(f'{SUBMISSIONS}{submission.pk}/retry-sound/').status_code == 200

    assert failure_rows(audio) == []
    assert claim(client, audio, worker).status_code == 200
