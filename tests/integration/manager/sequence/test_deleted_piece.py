# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #862: ``DELETE /api/jobs/<id>/`` of one piece or sound job of a sequence
version settles its shots, or their sound, and then the version.
"""

import pytest

from workers.models import SequenceSubmission

from ..unreal_pilot_helpers import JOBS, claim, ready_worker
from .sound_helpers import audio_jobs_of, claimed_audio
from .submission_helpers import (
    SUBMISSIONS, claimed_piece, measure_submission, piece_body, pieces_of, post_piece, shots_of, upload_all,
)

DELETED = 'A render of this shot was deleted; send the sequence again.'
SOUND_DELETED = 'The sound render was deleted; send the sequence again.'


def _delete(client, job):
    assert client.delete(f'{JOBS}{job.pk}/').status_code == 204


def _finish(client, piece):
    upload_all(client, piece)
    assert post_piece(client, piece, piece_body(piece)).status_code == 200


def _states(submission):
    submission.refresh_from_db()
    return submission.status, [(s.status, s.error_message) for s in shots_of(submission)]


@pytest.mark.django_db
def test_waiting_piece_beside_a_finished_one(admin_client, unreal, worker_with_token):
    """#862: the missing shot fails, the version ends, and the shot cannot be rendered again."""
    worker, client = worker_with_token
    submission, piece = claimed_piece(admin_client, unreal, worker, client, sound=False)
    _finish(client, piece)

    _delete(admin_client, pieces_of(submission)[1])

    assert _states(submission) == ('PARTLY_DONE', [('DONE', ''), ('DONE', ''), ('ERROR', DELETED)])
    resp = admin_client.post(f'{SUBMISSIONS}{submission.pk}/shots/{shots_of(submission)[2].index}/rerender/')
    assert (resp.status_code, resp.data) == (409, {'error': DELETED})


@pytest.mark.django_db
def test_a_finished_piece_leaves_its_frames(admin_client, unreal, worker_with_token):
    """#862: the frames of a deleted finished piece are stored, so its shots stay DONE."""
    worker, client = worker_with_token
    submission, piece = claimed_piece(admin_client, unreal, worker, client, sound=False)
    _finish(client, piece)

    _delete(admin_client, piece)

    assert _states(submission) == ('QUEUED', [('DONE', ''), ('DONE', ''), ('PENDING', '')])


@pytest.mark.django_db
def test_every_piece_deleted(admin_client, unreal, worker_with_token):
    """#862: a version with no piece left ends in ERROR."""
    worker, client = worker_with_token
    submission, _piece = claimed_piece(admin_client, unreal, worker, client, sound=False)

    for piece in pieces_of(submission):
        _delete(admin_client, piece)

    assert _states(submission) == ('ERROR', [('ERROR', DELETED)] * 3)


@pytest.mark.django_db
def test_a_canceled_version_stays_canceled(admin_client, unreal, worker_with_token):
    """#862: deleting a piece of a canceled version does not turn its shots into failures."""
    worker, client = worker_with_token
    submission, piece = claimed_piece(admin_client, unreal, worker, client, sound=False)
    assert admin_client.post(f'{SUBMISSIONS}{submission.pk}/cancel/').status_code == 200

    _delete(admin_client, piece)

    assert _states(submission) == ('CANCELED', [('CANCELED', '')] * 3)


@pytest.mark.django_db
def test_waiting_sound_job(admin_client, unreal, worker_with_token):
    """#862: the shots of its run lose their sound with a reason, instead of the version ending DONE without one."""
    worker, client = worker_with_token
    submission, job = claimed_audio(admin_client, unreal, worker, client)

    for audio in audio_jobs_of(submission):
        _delete(admin_client, audio)
    measure_submission(submission.asset)
    for piece in pieces_of(submission):
        ready_worker(worker)
        assert claim(client, piece, worker).status_code == 200
        piece.refresh_from_db()
        _finish(client, piece)

    assert [(s.sound_status, s.sound_error) for s in shots_of(submission)] == [('ERROR', SOUND_DELETED)] * 3
    submission = SequenceSubmission.objects.get(pk=submission.pk)
    assert (submission.status, submission.sound_status) == ('DONE', 'ERROR')
