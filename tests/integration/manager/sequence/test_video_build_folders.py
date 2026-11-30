# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for the sequence builds' folders, shutdown and cancel
checks (video-output spec VO-ENC-5, VO-ENC-9), with a fake ffmpeg and real
sound cuts.

Covers: every video and sound result is written in its own
``MEDIA_ROOT/.video-build/<hex>/`` folder and renamed into storage (the
same file, never copied), the folders go, and no run gets a time limit; a
run stopped with the manager leaves its item ASSEMBLING under this boot id
with no error (the next start resets it); after ``stop_all`` nothing is
claimed; a version canceled during a build starts no further ffmpeg run.
"""

import os
from unittest import mock

import pytest

from workers import video_ffmpeg, video_queue, video_sequence_build
from workers.models import SequenceSubmission
from workers.services.sequence_assembly import advance
from workers.video_ffmpeg import FFmpegStopped

from ..unreal_helpers import unreal_asset
from .build_helpers import BOOT, RUN_FFMPEG, FakeFfmpeg, build_all, finish_pieces, finish_sound, manual_queue, version
from .submission_helpers import VIDEO, shots_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def asset(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return unreal_asset()


def _media(settings, name):
    return os.path.realpath(os.path.join(settings.MEDIA_ROOT, name))


def _ready(admin_client, asset, worker_with_token, sound=False, video=VIDEO):
    worker, client = worker_with_token
    submission = version(admin_client, asset, worker, client, video_settings=video, sound=sound)
    if sound:
        finish_sound(client, worker, submission)
    finish_pieces(client, worker, submission)
    return submission


def _build(capture, submission, run):
    with manual_queue(), mock.patch(RUN_FFMPEG, run):
        build_all(capture, submission.pk)
    submission.refresh_from_db()
    return submission


def test_vo_enc_5_videos_and_sounds_are_renamed_from_build_folders(admin_client, asset, worker_with_token, settings,
                                                                   django_capture_on_commit_callbacks):
    """VO-ENC-5 (and the Unreal review): the sound items too are renamed in place, never copied."""
    submission = _ready(admin_client, asset, worker_with_token, sound=True)
    fake, moved, calls, real_move = FakeFfmpeg(), [], [], video_sequence_build.move_into_media

    def run(cmd, subject, **kwargs):
        calls.append(kwargs)
        return fake(cmd, subject, **kwargs)

    def move(source, name):
        status = os.stat(source)
        moved.append((source, name, (status.st_ino, status.st_dev)))
        return real_move(source, name)
    with mock.patch('workers.video_sequence_build.move_into_media', move):
        submission = _build(django_capture_on_commit_callbacks, submission, run)
    assert (submission.video_status, submission.sound_status) == ('DONE', 'DONE')
    assert calls and all('timeout' not in kwargs for kwargs in calls)
    assert {name.rsplit('/', 1)[1] for _source, name, _identity in moved} == {'video.mp4', 'sound.wav'}
    build_root = _media(settings, '.video-build')
    assert all(os.path.dirname(os.path.dirname(source)) == build_root for source, _name, _identity in moved)
    assert os.listdir(build_root) == []
    for _source, name, identity in moved:
        status = os.stat(_media(settings, name))
        assert (status.st_ino, status.st_dev) == identity, name


def test_vo_enc_9_a_run_stopped_with_the_manager_leaves_its_item_assembling(
        admin_client, asset, worker_with_token, django_capture_on_commit_callbacks):
    """Concurrency review B1: no ERROR is written; the next start resets the item to PENDING."""
    submission = _ready(admin_client, asset, worker_with_token)

    def stopped(*_args, **_kwargs):
        raise FFmpegStopped('stopped with the manager')
    submission = _build(django_capture_on_commit_callbacks, submission, stopped)
    assert {(shot.video_status, shot.video_error, shot.assembly_boot) for shot in shots_of(submission)} == {
        ('ASSEMBLING', '', BOOT)}


def test_vo_enc_9_after_stop_all_nothing_is_claimed(admin_client, asset, worker_with_token,
                                                    django_capture_on_commit_callbacks):
    submission = _ready(admin_client, asset, worker_with_token)
    video_ffmpeg.stop_all()
    fake = FakeFfmpeg()
    with manual_queue(), mock.patch(RUN_FFMPEG, fake):
        with django_capture_on_commit_callbacks(execute=True):
            advance(submission.pk)
        with django_capture_on_commit_callbacks(execute=True):
            ran = video_queue.run_pending_for_tests()
    assert ran == 3 and fake.commands == []
    assert {shot.video_status for shot in shots_of(submission)} == {'PENDING'}


def test_vo_enc_5_a_version_canceled_during_a_build_starts_no_further_run(
        admin_client, asset, worker_with_token, django_capture_on_commit_callbacks):
    """Concurrency review: with no time limit, a canceled build must not go on holding a semaphore slot."""
    submission = _ready(admin_client, asset, worker_with_token)
    fake = FakeFfmpeg()

    def run(cmd, subject, **kwargs):
        result = fake(cmd, subject, **kwargs)
        if 'concat' in cmd:  # the whole video: concat, then a probe run
            SequenceSubmission.objects.filter(pk=submission.pk).update(cancel_requested=True)
        return result
    _build(django_capture_on_commit_callbacks, submission, run)
    assert len(fake.of_kind('concat')) == 1 and fake.of_kind('probe') == []
