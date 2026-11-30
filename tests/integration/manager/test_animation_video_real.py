# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration test of an animation video build with the real FFmpeg
(video-output spec VO-RATE-3, VO-ENC-1, VO-ENC-3, VO-ENC-4, VO-ENC-8;
spec test 13, AC-4, AC-6).  Skipped when the manager's FFmpeg (the parts
check's path, else ``ffmpeg`` on the PATH) is not available.

Three 65x49 PNG frames at ``[24000, 1001]`` to MP4 with libx264: the
stored video is 64x48 (odd size cropped), has 3 frames, time base
``1/24000`` and every frame lasts 1001 ticks; it is the very file ffmpeg
wrote (same ``st_ino`` / ``st_dev``) and the build folder is gone.  The
real run goes through the product's runner, so its ``-progress`` output
and watchdog are exercised too.
"""

import os
import shutil
from fractions import Fraction
from unittest import mock

import pytest

from workers import video_assembler
from workers.video_ffmpeg import build_probe_command, resolve_ffmpeg_executable, run_ffmpeg_output
from workers.video_probe import FrameProbe

from .animation_video_helpers import assemble, created, done_frames

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(shutil.which(resolve_ffmpeg_executable()) is None, reason="the manager's FFmpeg is missing"),
]


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


def _probe(path):
    probe, dimensions = FrameProbe(), []

    def line(text):
        probe.line(text)
        if text.startswith('#dimensions 0:'):
            dimensions.append(text.split(':', 1)[1].strip())
    code, stderr = run_ffmpeg_output(build_probe_command(path), 'probe', on_line=line)
    assert code == 0, stderr
    return probe, dimensions


def test_vo_enc_ntsc_mp4_from_odd_frames_is_cropped_exact_and_renamed(admin_client, project, asset, media):
    animation = created(admin_client, project, asset, video={'preset': 'web_h264', 'framerate': [24000, 1001]})
    done_frames(animation, media, (1, 2, 3), size=(65, 49))
    written, real_run = {}, video_assembler.run_ffmpeg

    def run(cmd, subject):
        result = real_run(cmd, subject)
        status = os.stat(cmd[-1])
        written.update(path=cmd[-1], identity=(status.st_ino, status.st_dev))
        return result
    with mock.patch.object(video_assembler, 'run_ffmpeg', run):
        animation = assemble(animation)
    assert (animation.video_status, animation.video_error) == ('DONE', '')
    stored = os.path.join(str(media), *animation.video_file.name.split('/'))
    status = os.stat(stored)
    assert (status.st_ino, status.st_dev) == written['identity'] and not os.path.exists(written['path'])
    assert os.listdir(media / '.video-build') == []
    probe, dimensions = _probe(stored)
    assert dimensions == ['64x48']
    assert probe.count == 3 and probe.timebase == Fraction(1, 24000) and probe.durations == {1001}
