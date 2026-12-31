# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for animation video rates and builds with a fake ffmpeg
(video-output spec VO-RATE-1, VO-RATE-4, VO-ENC-1..3, VO-VID-9, VO-VID-10,
VO-VID-12).

Covers: an NTSC pair is accepted and stored as sent, and never reaches the
frame jobs as a scene rate; ``render.fps`` / ``render.fps_base`` in the
render settings do, and bad ones are refused; a build links every frame
from 1 in its own folder under ``MEDIA_ROOT/.video-build/``, renames the
result to the video's own name (``.../videos/<video id>/<slug>.mp4``) and
removes the folder; every status write locks the Animation row first and
touches only an ASSEMBLING row, and a failing ERROR write is tried again;
a missing frame or a failed rename fails the build; a video deleted during its build loses the new file; a run
stopped with the manager leaves the row ASSEMBLING; an unexpected error
stores only its class name.
"""

import os
from unittest import mock

import pytest
from django.db import OperationalError

from workers import video_assembler
from workers.models import AnimationVideo, Job
from workers.models.upload_paths import animation_video_name
from workers.video_build_files import MOVE_FAILED
from workers.video_ffmpeg import FFmpegStopped

from .animation_video_helpers import (
    ANIMATIONS, NTSC, assemble, created, done_frames, payload, video_lock_order, video_of,
)
from .sequence.submission_helpers import ffmpeg_ready

RUN_FFMPEG = 'workers.video_assembler.run_ffmpeg'

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


class TestRates:

    def test_vo_rate_1_and_4_an_ntsc_pair_is_stored_as_sent_and_never_set_on_the_scene(
            self, admin_client, project, asset):
        animation = created(admin_client, project, asset, video=NTSC)
        assert video_of(animation).settings['framerate'] == [24000, 1001]
        jobs = list(Job.objects.filter(animation=animation))
        assert len(jobs) == 3
        assert all('render.fps' not in job.render_settings and 'render.fps_base' not in job.render_settings
                   for job in jobs)

    def test_vo_rate_4_scene_rate_keys_reach_the_frame_jobs(self, admin_client, project, asset):
        animation = created(admin_client, project, asset, video=NTSC,
                            render_settings={'render.fps': 24, 'render.fps_base': 1.001})
        assert {(job.render_settings['render.fps'], job.render_settings['render.fps_base'])
                for job in Job.objects.filter(animation=animation)} == {(24, 1.001)}

    def test_vo_rate_4_a_bad_scene_rate_key_is_refused_by_the_api(self, admin_client, project, asset):
        """API wiring only; the limits are covered in tests/unit/manager/test_video_rate_validation.py."""
        response = admin_client.post(ANIMATIONS, payload(project, asset, render_settings={'render.fps': True}),
                                     format='json')
        assert response.status_code == 400 and 'must be' in str(response.data['render_settings'])


class FakeRun:
    """A ``run_ffmpeg`` stand-in: lists the pattern's folder, writes the output, then runs ``then``."""

    def __init__(self, then=None):
        self.commands, self.listed, self.then = [], [], then

    def __call__(self, cmd, _subject):
        self.commands.append(cmd)
        pattern = cmd[cmd.index('-i') + 1]
        self.listed.append((os.path.dirname(pattern), sorted(os.listdir(os.path.dirname(pattern)))))
        with open(cmd[-1], 'wb') as handle:
            handle.write(b'fake video')
        self.inode = os.stat(cmd[-1]).st_ino
        if self.then:
            self.then()
        return True, None


@pytest.fixture
def built(admin_client, project, asset, media):
    """The PENDING video of an animation with three DONE frames."""
    animation = created(admin_client, project, asset, video=NTSC)
    done_frames(animation, media, (1, 2, 3))
    return video_of(animation)


class TestBuild:

    def test_vo_enc_1_to_3_and_vo_vid_10_frames_linked_and_the_result_renamed_to_the_video_name(
            self, built, project, media):
        fake = FakeRun()
        with mock.patch(RUN_FFMPEG, fake):
            video = assemble(built)
        assert (video.status, video.error) == ('DONE', '') and video.completed_at is not None
        assert video.file.name == (
            f'assets/{project.pk}/outputs/rateanim-{video.animation_id}/videos/{video.pk}/rateanim.mp4')
        stored = media / video.file.name
        assert stored.read_bytes() == b'fake video' and os.stat(stored).st_ino == fake.inode
        folder, listed = fake.listed[0]
        assert listed == ['frame_000001.png', 'frame_000002.png', 'frame_000003.png']
        assert os.path.dirname(folder) == os.path.join(os.path.realpath(media), '.video-build')
        assert os.listdir(os.path.dirname(folder)) == []
        cmd = fake.commands[0]
        assert cmd[cmd.index('-start_number') + 1] == '1' and cmd[cmd.index('-framerate') + 1] == '24000/1001'

    @pytest.mark.parametrize('result, expected', [
        ((True, None), 'DONE'), ((False, 'FFmpeg failed.'), 'ERROR'),
    ], ids=['done', 'error'])
    def test_vo_vid_9_every_status_write_locks_the_animation_row_first(self, built, result, expected):
        AnimationVideo.objects.filter(pk=built.pk).update(status='ASSEMBLING')
        run = FakeRun() if result[0] else mock.Mock(return_value=result)
        with mock.patch(RUN_FFMPEG, run), ffmpeg_ready():
            assert video_lock_order(lambda: video_assembler.assemble_animation_video(built.pk), built.animation_id) == 1
        built.refresh_from_db()
        assert built.status == expected

    @pytest.mark.parametrize('failures, expected', [(1, 'ERROR'), (video_assembler.FAIL_ATTEMPTS, 'ASSEMBLING')],
                             ids=['once', 'always'])
    def test_conc_2_a_failing_error_write_is_tried_again(self, built, failures, expected):
        """One database error must not leave the row ASSEMBLING (and its animation blocked) until a restart."""
        real, calls = video_assembler._assembling, []

        def flaky(video):
            calls.append(video.pk)
            if len(calls) <= failures:
                raise OperationalError('database is locked')
            return real(video)
        AnimationVideo.objects.filter(pk=built.pk).update(status='ASSEMBLING')
        with mock.patch(RUN_FFMPEG, return_value=(False, 'FFmpeg failed.')), ffmpeg_ready(), \
                mock.patch.object(video_assembler, '_assembling', flaky), \
                mock.patch.object(video_assembler.logger, 'exception') as logged:
            video_assembler.assemble_animation_video(built.pk)
        built.refresh_from_db()
        assert built.status == expected
        assert len(calls) == min(failures + 1, video_assembler.FAIL_ATTEMPTS)
        assert logged.call_count == (expected == 'ASSEMBLING')

    def test_vo_vid_9_a_failure_never_overwrites_a_row_no_longer_assembling(self, built):
        """Review note: ``_fail`` wrote ERROR with no lock and no ASSEMBLING filter."""
        AnimationVideo.objects.filter(pk=built.pk).update(status='DONE')
        with mock.patch('workers.services.parts_check.get_status') as status:
            status.return_value.status = 'installing'
            video_assembler.assemble_animation_video(built.pk)
        built.refresh_from_db()
        assert (built.status, built.error) == ('DONE', '')

    def test_vo_vid_12_a_missing_frame_fails_the_build_before_ffmpeg(self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 3))
        fake = FakeRun()
        with mock.patch(RUN_FFMPEG, fake):
            video = assemble(video_of(animation))
        assert (video.status, video.error) == (
            'ERROR', 'Frame 2 has no rendered file; render it again, or create the animation again if its job was deleted.')
        assert fake.commands == [] and os.listdir(media / '.video-build') == []

    def test_vo_enc_3_a_failed_rename_fails_the_build(self, built, media):
        with mock.patch(RUN_FFMPEG, FakeRun()), \
                mock.patch('workers.video_build_files._replace', side_effect=OSError(18, 'cross-device')):
            video = assemble(built)
        assert (video.status, video.error) == ('ERROR', MOVE_FAILED)
        assert not video.file and os.listdir(media / '.video-build') == []

    def test_vo_vid_9_a_video_deleted_during_its_build_loses_only_its_new_file(self, built, media):
        with mock.patch(RUN_FFMPEG, FakeRun()):
            kept = assemble(built).file.name
        other = AnimationVideo.objects.create(animation_id=built.animation_id, settings=built.settings)
        new_name = animation_video_name(built.animation, other.pk, 'mp4')
        AnimationVideo.objects.filter(pk=other.pk).update(status='ASSEMBLING')
        with mock.patch(RUN_FFMPEG, FakeRun(then=lambda: AnimationVideo.objects.filter(pk=other.pk).delete())), \
                mock.patch.object(video_assembler.logger, 'info') as info, ffmpeg_ready():
            video_assembler.assemble_animation_video(other.pk)
        assert not AnimationVideo.objects.filter(pk=other.pk).exists()
        assert (media / kept).exists() and not (media / new_name).exists()
        assert 'no longer assembling' in info.call_args_list[0].args[0]

    def test_vo_enc_9_a_run_stopped_with_the_manager_leaves_the_row_assembling(self, built, media):
        with mock.patch(RUN_FFMPEG, side_effect=FFmpegStopped('stopped')):
            video = assemble(built)
        assert (video.status, video.error) == ('ASSEMBLING', '')
        assert os.listdir(media / '.video-build') == []

    def test_security_review_an_unexpected_error_stores_only_its_class_name(self, built):
        with mock.patch(RUN_FFMPEG, side_effect=RuntimeError('C:/secret/path')):
            video = assemble(built)
        assert (video.status, video.error) == ('ERROR', 'The build failed (RuntimeError).')
