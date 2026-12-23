# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A failed animation video build's text, as its owner reads it (UR-OW-7):
FFmpeg's stderr quotes the manager's paths, so it goes to the log only.
"""
from unittest import mock

import pytest

from workers import video_ffmpeg_run

from .accounts.helpers import make_user, sign_in
from .animation_video_helpers import VIDEOS, NTSC, assemble, created, done_frames, video_of

pytestmark = pytest.mark.django_db

STDERR = (r"C:\Users\made.up.user\media\frame_%06d.png: Invalid data" "\n"
          r"\\MADEUPSERVER\renders\out.mp4: Permission denied" "\n")


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


@pytest.mark.parametrize('result, text', [
    ((1, STDERR), 'FFmpeg failed (exit 1); see the manager log.'),
    ((None, video_ffmpeg_run.STALL_MESSAGE), video_ffmpeg_run.STALL_MESSAGE),
], ids=['exit code', 'stalled'])
def test_ur_ow_7_a_failed_build_shows_the_owner_no_ffmpeg_output(admin_client, project, asset, media, result, text):
    owner = make_user('ann')
    project.owner = owner
    project.save(update_fields=['owner'])
    animation = created(admin_client, project, asset, video=NTSC)
    done_frames(animation, media, (1, 2, 3))

    with mock.patch.object(video_ffmpeg_run, 'run_ffmpeg_output', return_value=result), \
            mock.patch.object(video_ffmpeg_run.logger, 'error') as logged:
        video = assemble(video_of(animation))

    response = sign_in(owner).get(f'{VIDEOS}{video.pk}/')
    assert (video.status, video.error, response.data['error']) == ('ERROR', text, text)
    if result[0] is not None:
        assert STDERR in logged.call_args.args
