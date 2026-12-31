# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for an Unreal sequence version in the list of renders and its strip (#867)."""

import pytest

from workers.models import Job, JobStatus, SequenceShot, SequenceSubmission
from workers.services.sequence_status import refresh_submission

from ..accounts.helpers import make_user, sign_in
from ..file_answers import close_file_answer
from ..render_action_helpers import checked_actions, listed
from .submission_helpers import claimed_piece, pieces_of, piece_body, post_piece, submit, upload_all

pytestmark = pytest.mark.django_db


def _give_to(asset, **fields):
    user = make_user('ann', **fields)
    asset.project.owner = user
    asset.project.save()
    return sign_in(user)


def test_a_version_whose_shots_are_being_read(admin_client, unreal):
    """#867: nothing is rendered yet; it can be canceled and deleted."""
    submission, _ = submit(admin_client, unreal, resolution_x=128, resolution_y=72)
    shown = listed(admin_client, unreal.project_id)
    assert (shown['kind'], shown['size'], shown['videos']) == ('sequence', {'width': 128, 'height': 72}, 'none')
    assert checked_actions(admin_client, unreal.project_id) == {'cancel', 'delete', 'priority'}
    strip = admin_client.get(f'/api/projects/{unreal.project_id}/renders/sequence/{submission.pk}/pictures/').data
    assert strip == {'total': 0, 'done': 0, 'pictures': []}


def test_a_version_that_renders_and_is_canceled(admin_client, unreal, worker_with_token):
    """#867: no delete while a piece renders; after the cancel nothing of it can be rendered again."""
    submission, _piece = claimed_piece(admin_client, unreal, *worker_with_token)
    shown = listed(admin_client, unreal.project_id)
    assert (shown['state'], shown['machines']) == ('rendering', [worker_with_token[0].name])
    assert shown['size'] == {'width': 64, 'height': 36}  # the preset's
    assert checked_actions(admin_client, unreal.project_id) == {'cancel', 'priority'}
    assert admin_client.post(f'/api/sequence-submissions/{submission.pk}/cancel/').status_code == 200
    assert checked_actions(admin_client, unreal.project_id) == {'delete', 'priority'}


def _half_done(admin_client, unreal, worker, client):
    """One piece finished with its frames, the other failed; the sound jobs are out of the way."""
    submission, piece = claimed_piece(admin_client, unreal, worker, client, sound=False)
    upload_all(client, piece)
    assert post_piece(client, piece, piece_body(piece)).status_code == 200
    failed = pieces_of(submission)[1]
    Job.objects.filter(pk=failed.pk).update(status=JobStatus.ERROR, error_message='The map is missing.')
    refresh_submission(submission.pk)
    return submission, piece


def test_a_failed_piece(admin_client, unreal, worker_with_token):
    """#867: its shots can be rendered again, the finished ones downloaded; the reason names no machine."""
    submission, piece = _half_done(admin_client, unreal, *worker_with_token)
    assert checked_actions(admin_client, unreal.project_id) == {'retry', 'delete', 'download', 'priority'}
    shown = listed(admin_client, unreal.project_id)
    assert (shown['state'], shown['reason']) == ('failed', '1 of 3 shots did not finish. sh030: The map is missing.')

    url = f'/api/projects/{unreal.project_id}/renders/sequence/{submission.pk}/pictures/'
    strip = admin_client.get(url).data
    assert (strip['total'], strip['done'], [picture['frame'] for picture in strip['pictures']]) == (2, 1, [piece.end_frame])
    picture = admin_client.get(strip['pictures'][0]['image'])
    assert picture.status_code == 200 and b''.join(picture.streaming_content).startswith(b'\x89PNG')
    close_file_answer(picture)


@pytest.mark.parametrize('ticked, expected', [
    (True, {'retry', 'delete', 'download', 'priority'}), (False, {'delete', 'download'}),
], ids=['may-send', 'may-not'])
def test_without_permission_for_unreal_work(admin_client, unreal, worker_with_token, ticked, expected):
    """#867: such a user reads, downloads and deletes their version, and starts nothing."""
    _half_done(admin_client, unreal, *worker_with_token)
    ann = _give_to(unreal, may_send_unreal=ticked)
    assert checked_actions(ann, unreal.project_id) == expected
    assert listed(ann, unreal.project_id)['machines'] is None


def test_a_version_that_goes_on_with_a_failed_shot(admin_client, unreal, worker_with_token):
    """#875: which shot failed and why, while another piece renders."""
    submission, piece = _half_done(admin_client, unreal, *worker_with_token)
    Job.objects.filter(pk=piece.pk).update(status=JobStatus.RENDERING)
    refresh_submission(submission.pk)
    shown = listed(admin_client, unreal.project_id)
    assert (shown['state'], shown['reason'], shown['first_failure']) == (
        'rendering', None, 'sh030: The map is missing.')


def test_a_file_being_built_keeps_the_version(admin_client, unreal, worker_with_token):
    """#867: no delete while the video of the version or of a shot is written."""
    submission, _piece = _half_done(admin_client, unreal, *worker_with_token)
    SequenceShot.objects.filter(submission=submission, index=1).update(video_status='ASSEMBLING')
    assert 'delete' not in checked_actions(admin_client, unreal.project_id)


@pytest.mark.parametrize('status, video, shown', [
    ('RENDERING', None, 'building'), ('DONE', 'DONE', 'ready'), ('PARTLY_DONE', 'ERROR', 'failed'), ('CANCELED', None, 'none'),
])
def test_the_video_of_a_version(admin_client, unreal, status, video, shown):
    """#867: building until it is there; none for a version that ended without one."""
    submission, _ = submit(admin_client, unreal)
    SequenceSubmission.objects.filter(pk=submission.pk).update(
        status=status, video_settings={'container': 'mp4'}, video_status=video)
    assert listed(admin_client, unreal.project_id)['videos'] == shown


def test_what_the_machine_list_says_of_a_piece(admin_client, unreal, worker_with_token):
    """#878: the shot a piece renders, the first and the last of several, and the newest finished picture."""
    worker, client = worker_with_token
    submission, piece = claimed_piece(admin_client, unreal, worker, client)
    shots = list(SequenceShot.objects.filter(submission=submission).order_by('index'))

    def shown():
        row = next(row for row in admin_client.get('/api/heartbeat/').data if row['id'] == worker.pk)
        return [(job['piece'], job['thumbnail']) for job in row['running_jobs']]

    def renders(start, end):
        Job.objects.filter(pk=piece.pk).update(start_frame=start, end_frame=end)
    renders(shots[1].start_frame, shots[1].end_frame - 1)
    assert shown() == [(shots[1].name, None)]
    renders(shots[0].start_frame, shots[2].start_frame)
    other = pieces_of(submission)[1]
    Job.objects.filter(pk=other.pk).update(status=JobStatus.DONE, thumbnail='piece.png')
    assert shown() == [(f'{shots[0].name} to {shots[2].name}', 'http://testserver/media/piece.png')]
