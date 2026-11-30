# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for animation video rates and builds with a fake ffmpeg
(video-output spec VO-RATE-1, VO-RATE-4, VO-ENC-1..3, VO-VID-12).

Covers: an NTSC pair is accepted and stored as sent, and never reaches the
frame jobs as a scene rate; ``render.fps`` / ``render.fps_base`` in the
render settings do, and bad ones are refused; a build links every frame
from 1 in its own folder under ``MEDIA_ROOT/.video-build/``, renames the
result into storage under a name of its own (the build folder's hex) and
removes the folder; the previous video goes only after the row update; a
missing frame or a failed rename fails the build; a row that stopped
assembling loses only the new file; a run stopped with the manager leaves
the row ASSEMBLING; an unexpected error stores only its class name.
"""

import os
from unittest import mock

import pytest

from workers.models import Animation, Job
from workers.models.upload_paths import animation_video_upload_path
from workers.video_build_files import MOVE_FAILED
from workers.video_ffmpeg import FFmpegStopped

from .animation_video_helpers import ANIMATIONS, assemble, created, done_frames, payload

NTSC = {'preset': 'web_h264', 'framerate': [24000, 1001]}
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
        assert animation.video_settings['framerate'] == [24000, 1001]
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


class TestBuild:

    def test_vo_enc_1_to_3_frames_linked_in_a_build_folder_and_the_result_renamed_into_storage(
            self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 2, 3))
        fake = FakeRun()
        with mock.patch(RUN_FFMPEG, fake):
            animation = assemble(animation)
        assert (animation.video_status, animation.video_error) == ('DONE', '')
        folder, listed = fake.listed[0]
        assert animation.video_file.name == animation_video_upload_path(
            animation, f'rateanim-{os.path.basename(folder)}.mp4')
        stored = media / animation.video_file.name
        assert stored.read_bytes() == b'fake video' and os.stat(stored).st_ino == fake.inode
        assert listed == ['frame_000001.png', 'frame_000002.png', 'frame_000003.png']
        assert os.path.dirname(folder) == os.path.join(os.path.realpath(media), '.video-build')
        assert os.listdir(os.path.dirname(folder)) == []
        cmd = fake.commands[0]
        assert cmd[cmd.index('-start_number') + 1] == '1' and cmd[cmd.index('-framerate') + 1] == '24000/1001'

    def test_vo_enc_3_a_new_build_has_its_own_name_and_the_old_file_goes_after_the_update(
            self, admin_client, project, asset, media, django_capture_on_commit_callbacks):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 2, 3))
        with mock.patch(RUN_FFMPEG, FakeRun()):
            first = assemble(animation).video_file.name
            with django_capture_on_commit_callbacks(execute=False) as callbacks:
                second = assemble(animation).video_file.name
            assert (media / first).exists()  # kept until the row update commits
            for callback in callbacks:
                callback()
        assert first != second and (media / second).exists() and not (media / first).exists()

    def test_vo_vid_12_a_missing_frame_fails_the_build_before_ffmpeg(self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 3))
        fake = FakeRun()
        with mock.patch(RUN_FFMPEG, fake):
            animation = assemble(animation)
        assert (animation.video_status, animation.video_error) == (
            'ERROR', 'Frame 2 has no rendered file; render it again.')
        assert fake.commands == [] and os.listdir(media / '.video-build') == []

    def test_vo_enc_3_a_failed_rename_fails_the_build(self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 2, 3))
        with mock.patch(RUN_FFMPEG, FakeRun()), \
                mock.patch('workers.video_build_files._replace', side_effect=OSError(18, 'cross-device')):
            animation = assemble(animation)
        assert (animation.video_status, animation.video_error) == ('ERROR', MOVE_FAILED)
        assert not animation.video_file and os.listdir(media / '.video-build') == []

    def test_vo_enc_3_a_row_no_longer_assembling_loses_the_new_file(self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 2, 3))

        def stopped():
            Animation.objects.filter(pk=animation.pk).update(video_status='ERROR', video_error='stopped')
        with mock.patch(RUN_FFMPEG, FakeRun()):
            kept = assemble(animation).video_file.name
        with mock.patch(RUN_FFMPEG, FakeRun(then=stopped)):
            animation = assemble(animation)
        assert (animation.video_status, animation.video_error, animation.video_file.name) == ('ERROR', 'stopped', kept)
        assert (media / kept).exists()
        assert os.listdir(os.path.dirname(media / kept)) == [os.path.basename(kept)]

    def test_vo_enc_9_a_run_stopped_with_the_manager_leaves_the_row_assembling(
            self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 2, 3))
        with mock.patch(RUN_FFMPEG, side_effect=FFmpegStopped('stopped')):
            animation = assemble(animation)
        assert (animation.video_status, animation.video_error) == ('ASSEMBLING', '')
        assert os.listdir(media / '.video-build') == []

    def test_security_review_an_unexpected_error_stores_only_its_class_name(self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 2, 3))
        with mock.patch(RUN_FFMPEG, side_effect=RuntimeError('C:/secret/path')):
            animation = assemble(animation)
        assert (animation.video_status, animation.video_error) == ('ERROR', 'The build failed (RuntimeError).')
