# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#899: a database error while a sequence build is claimed, recorded or settled
does not leave its item waiting or assembling until the next manager start.

The queue runs in the test's thread; a key that is queued again is queued at
once, and the pause is recorded.
"""

from unittest import mock

import pytest

from tests._database_errors import failing_statements
from workers import video_queue, video_retry, video_sequence
from workers.models import SequenceSubmission

from ..unreal_helpers import unreal_asset
from .build_helpers import RUN_FFMPEG, FakeFfmpeg, build_all, finish_pieces, items, manual_queue, version
from .submission_helpers import SUBMISSIONS, VIDEO, shots_of

pytestmark = pytest.mark.django_db
ITEM_WRITE = r'^UPDATE \W?workers_sequenceshot\W? SET \W?video_status'


@pytest.fixture
def pauses():
    """The pauses asked for; the key is queued again at once."""
    seen = []
    with mock.patch.object(video_queue, '_queue_later', lambda key, seconds: (seen.append(seconds), video_queue.enqueue(key))):
        yield seen


@pytest.fixture
def submission(admin_client, settings, tmp_path, worker_with_token):
    """A version with every piece done: its three shot videos wait, then the whole video."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    worker, client = worker_with_token
    made = version(admin_client, unreal_asset(), worker, client, video_settings=VIDEO, sound=False)
    finish_pieces(client, worker, made)
    return made


def _build(submission, capture, fake=None):
    with manual_queue(), mock.patch(RUN_FFMPEG, fake or FakeFfmpeg()):
        build_all(capture, submission.pk)
    submission.refresh_from_db()


def _failing_once(name):
    real, calls = getattr(video_sequence, name), []

    def flaky(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise video_retry.DATABASE_ERRORS[1]('connection already closed')
        return real(*args, **kwargs)
    return mock.patch.object(video_sequence, name, flaky)


@pytest.mark.parametrize('step', ['claim', 'record', '_settle'])
def test_899_one_error_in_any_step_still_ends_in_the_finished_version(
        submission, pauses, django_capture_on_commit_callbacks, step):
    """Before the fix a lost claim left the item PENDING, a lost result made it ERROR, a lost advance the version open."""
    with _failing_once(step):
        _build(submission, django_capture_on_commit_callbacks)
    assert pauses == [video_retry.PAUSES[0]]
    assert (submission.status, submission.video_status) == ('DONE', 'DONE')
    assert {items(shot)[0] for shot in shots_of(submission)} == {'DONE'}


def test_899_the_whole_video_left_assembling_is_built_again(submission, pauses, django_capture_on_commit_callbacks):
    """The whole item is ready only while it waits, so what the failed task left goes back to waiting first."""
    real = video_sequence.record

    def flaky(key, *args):
        if key[1] is None and not pauses:
            raise video_retry.DATABASE_ERRORS[0]('deadlock detected')
        return real(key, *args)
    with mock.patch.object(video_sequence, 'record', flaky):
        _build(submission, django_capture_on_commit_callbacks)
    assert len(pauses) == 1 and (submission.status, submission.video_status) == ('DONE', 'DONE')


def test_899_errors_that_go_on_end_in_a_stated_error_and_the_delete_works_again(
        admin_client, submission, pauses, django_capture_on_commit_callbacks):
    """Every try of the first shot and the first write of its error fail; then the error stands and nothing builds."""
    shot = shots_of(submission)[0]
    tries = 1 + len(video_retry.PAUSES)
    with manual_queue(), mock.patch(RUN_FFMPEG, FakeFfmpeg()), failing_statements(ITEM_WRITE, tries + 1) as hit:
        video_queue.enqueue((submission.pk, shot.index, 'video'))
        with django_capture_on_commit_callbacks(execute=True):
            video_queue.run_pending_for_tests()
    shot.refresh_from_db()
    assert len(hit) == tries + 1
    assert pauses == [*video_retry.PAUSES, video_retry.PAUSES[-1], video_retry.PAUSES[-1]]
    assert (shot.video_status, shot.video_error) == ('ERROR', video_retry.GAVE_UP)
    assert admin_client.delete(f'{SUBMISSIONS}{submission.pk}/').status_code == 204
    assert not SequenceSubmission.objects.exists()
