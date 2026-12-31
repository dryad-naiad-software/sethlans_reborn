# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The render history of Unreal versions (#885): every end of a piece is kept, and nothing that is no render."""

import pytest

from workers.models import Job, RenderRecord, SequenceShot

from ..job_retry_helpers import JOBS
from ..render_record_helpers import CARD, results
from ..unreal_pilot_helpers import claimed_pilot
from .refusal_helpers import refuse
from .sequence_helpers import claimed_shots_job
from .sound_helpers import claimed_audio
from .submission_helpers import SUBMISSIONS, claimed_piece, piece_body, post_piece, upload_all

pytestmark = pytest.mark.django_db


def _finish(job, submission, client, admin):
    upload_all(client, job)
    return post_piece(client, job, piece_body(job, render_s=41.6))


def _refuse(job, submission, client, admin):
    return refuse(client, job)


def _release(reason):
    return lambda job, submission, client, admin: client.post(f'{JOBS}{job.pk}/release/', {'reason': reason},
                                                              format='json')


WAYS = {
    'done': (_finish, 'done', 42),
    'refused': (_refuse, 'handed_back', None),
    'shutdown': (_release('shutdown'), 'handed_back', None),
    'counted-release': (_release('dispatch_failed'), 'handed_back', None),
    'cancel-version': (lambda job, submission, client, admin: admin.post(f'{SUBMISSIONS}{submission.pk}/cancel/'),
                       'canceled', None),
    'delete-piece': (lambda job, submission, client, admin: admin.delete(f'{JOBS}{job.pk}/'), 'canceled', None),
}


@pytest.mark.parametrize('way', WAYS)
def test_one_record_of_the_piece(way, unreal, worker_with_token, admin_client):
    """#885: with the name of the version, its first shots, and the machine and card of the claim."""
    act, result, seconds = WAYS[way]
    worker, client = worker_with_token
    submission, job = claimed_piece(admin_client, unreal, worker, client)
    Job.objects.filter(pk=job.pk).update(claim_device=CARD)
    generation = Job.objects.values_list('claim_generation', flat=True).get(pk=job.pk)
    pk = job.pk
    response = act(job, submission, client, admin_client)
    assert response.status_code < 300, response.data
    assert results() == [(pk, generation, result, worker.name, seconds)]
    record = RenderRecord.objects.get()
    assert (record.render_name, record.renderer, record.render_engine) == (submission.name, 'UNREAL', '')
    assert (record.piece_kind, record.first_shot, record.last_shot, record.frame) == ('shots', 1, 2, None)
    assert (record.part_of_shot, record.device, record.project_name) == (False, CARD, unreal.project.name)


@pytest.mark.parametrize('longer, part', [(False, False), (True, True)], ids=['whole', 'part'])
def test_a_piece_of_one_shot(longer, part, unreal, worker_with_token, admin_client):
    """#885: "part of shot 1" when the shot reaches over the frames of the piece, else the shot itself."""
    worker, client = worker_with_token
    submission, job = claimed_piece(admin_client, unreal, worker, client)
    SequenceShot.objects.filter(submission=submission).exclude(index=1).delete()
    SequenceShot.objects.filter(submission=submission).update(start_frame=0, end_frame=12 if longer else 4)
    settings = {**job.render_settings, 'unreal.piece_shots': [[1, 0, 4]]}
    Job.objects.filter(pk=job.pk).update(render_settings=settings, start_frame=0, end_frame=3)
    assert admin_client.post(f'{JOBS}{job.pk}/cancel/').status_code == 200
    record = RenderRecord.objects.get()
    assert (record.first_shot, record.last_shot, record.part_of_shot) == (1, 1, part)


@pytest.mark.parametrize('claimed', [claimed_audio, claimed_shots_job, claimed_pilot], ids=['sound', 'shots', 'test'])
def test_no_record_of_other_work(claimed, unreal, worker_with_token, admin_client):
    """#885: sound jobs, shot readings and memory tests are no renders."""
    worker, client = worker_with_token
    made = claimed(admin_client, unreal, worker, client)
    job = made[1] if isinstance(made, tuple) else made
    assert Job.objects.get(pk=job.pk).status == 'RENDERING'
    assert admin_client.post(f'{JOBS}{job.pk}/cancel/').status_code == 200
    assert not RenderRecord.objects.exists()
