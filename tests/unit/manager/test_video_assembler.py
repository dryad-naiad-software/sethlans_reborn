# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the animation video build: the ffmpeg command, the frame
list and the frame links (video-output spec VO-RATE-3, VO-ENC-2, VO-ENC-4,
VO-ENC-6, VO-ENC-8, VO-VID-12; spec test 12).
"""

import os
from types import SimpleNamespace

import pytest

from workers import video_assembler, video_sequence_build
from workers.video_assembler import VideoBuildError, build_ffmpeg_command, frame_files, link_frames

H264 = {'codec': 'libx264', 'container': 'mp4', 'framerate': 24, 'crf': 23}


@pytest.fixture(autouse=True)
def _ffmpeg_path(monkeypatch):
    monkeypatch.setattr('workers.video_ffmpeg.resolve_ffmpeg_executable', lambda: 'ffmpeg')


def _settings(**changes):
    return {**H264, **changes}


class TestBuildFfmpegCommand:

    def test_vo_enc_h264_command(self):
        """VO-ENC-2 (start number 1), VO-ENC-4 (progress, no stdin), VO-ENC-8 (crop to even)."""
        cmd = build_ffmpeg_command('/tmp/frame_%06d.png', '/tmp/out.mp4', H264)
        assert cmd[1:] == [
            '-y', '-nostdin', '-progress', 'pipe:1', '-nostats',
            '-framerate', '24', '-start_number', '1', '-i', '/tmp/frame_%06d.png',
            '-vf', 'crop=trunc(iw/2)*2:trunc(ih/2)*2',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '23',
            '/tmp/out.mp4',
        ]

    @pytest.mark.parametrize('codec, container, crop', [
        ('libx264', 'mp4', True), ('libx265', 'mp4', True), ('libvpx-vp9', 'webm', True), ('prores_ks', 'mov', False),
    ])
    def test_vo_enc_8_only_4_2_0_codecs_crop_odd_sizes(self, codec, container, crop):
        cmd = build_ffmpeg_command('f_%06d.png', 'o.' + container, _settings(codec=codec, container=container))
        assert ('-vf' in cmd) == crop
        if crop:
            assert cmd.index('-vf') < cmd.index('-c:v')

    @pytest.mark.parametrize('rate, text', [([24000, 1001], '24000/1001'), ([30000, 1001], '30000/1001'),
                                            ([60000, 1001], '60000/1001'), (120, '120')], ids=str)
    def test_vo_rate_3_rate_goes_to_the_image2_input_as_a_fraction(self, rate, text):
        cmd = build_ffmpeg_command('f_%06d.png', 'o.mp4', _settings(framerate=rate))
        assert cmd[cmd.index('-framerate') + 1] == text and cmd.index('-framerate') < cmd.index('-i')

    def test_vo_enc_8_prores_command_no_crf_and_no_crop(self):
        cmd = build_ffmpeg_command('f.png', 'o.mov', _settings(codec='prores_ks', container='mov', crf=0))
        assert '-crf' not in cmd and cmd[cmd.index('-pix_fmt') + 1] == 'yuva444p10le'

    @pytest.mark.parametrize('changes, message', [
        ({'codec': 'libfake'}, 'Invalid codec'), ({'container': 'avi'}, 'Invalid container'),
        ({'framerate': 0}, 'Invalid framerate'), ({'framerate': True}, 'Invalid framerate'),
        ({'crf': 52}, 'Invalid crf'),
    ], ids=['codec', 'container', 'rate-0', 'rate-true', 'crf'])
    def test_security_review_allowlists_still_apply(self, changes, message):
        with pytest.raises(ValueError, match=message):
            build_ffmpeg_command('f.png', 'o.mp4', _settings(**changes))


def _animation(start=1, end=5, step=2):
    return SimpleNamespace(pk=7, start_frame=start, end_frame=end, frame_step=step, tiling_config='NONE')


@pytest.fixture
def media(settings, tmp_path):
    root = tmp_path / 'media'
    (root / 'out').mkdir(parents=True)
    settings.MEDIA_ROOT = str(root)
    return root


def _done(monkeypatch, names):
    monkeypatch.setattr(video_assembler, '_done_names', lambda _animation: names)


class TestFrameFiles:
    """VO-VID-12, VO-ENC-2: the whole frame list, each a checked regular file; nothing skipped."""

    def test_vo_vid_12_every_frame_in_order(self, media, monkeypatch):
        for number in (1, 3, 5):
            (media / 'out' / f'f{number}.png').write_bytes(b'x')
        _done(monkeypatch, {5: 'out/f5.png', 1: 'out/f1.png', 3: 'out/f3.png', 2: 'out/f1.png'})
        paths = frame_files(_animation())
        assert [os.path.basename(path) for path in paths] == ['f1.png', 'f3.png', 'f5.png']

    @pytest.mark.parametrize('names', [{1: 'out/f1.png', 5: 'out/f1.png'}, {1: 'out/f1.png', 3: '', 5: 'out/f1.png'},
                                       {1: 'out/f1.png', 3: 'out/gone.png', 5: 'out/f1.png'}],
                             ids=['no-row', 'empty-name', 'no-file'])
    def test_vo_vid_12_a_missing_frame_fails_the_build(self, media, monkeypatch, names):
        (media / 'out' / 'f1.png').write_bytes(b'x')
        _done(monkeypatch, names)
        with pytest.raises(VideoBuildError, match=(
                r'^Frame 3 has no rendered file; render it again, or create the animation again '
                r'if its job was deleted\.$')):
            frame_files(_animation())

    def test_vo_enc_2_a_sibling_folder_sharing_the_prefix_is_outside(self, media, monkeypatch, tmp_path):
        (tmp_path / 'media2').mkdir()
        (tmp_path / 'media2' / 'f.png').write_bytes(b'x')
        _done(monkeypatch, {1: '../media2/f.png'})
        with pytest.raises(VideoBuildError, match=r'^Frame 1 is outside the media folder\.$'):
            frame_files(_animation(1, 1, 1))


class TestLinkFrames:
    """VO-ENC-2: contiguous links from 1 with the format's extension; hard link, else symlink, never a copy."""

    def test_vo_enc_2_hard_links_numbered_from_1_with_the_format_extension(self, tmp_path):
        sources = []
        for name in ('0042.jpeg', 'odd-name', '0099.PNG'):
            (tmp_path / name).write_bytes(name.encode())
            sources.append(str(tmp_path / name))
        folder = tmp_path / 'build'
        folder.mkdir()
        pattern = link_frames(sources, str(folder), '.png')
        assert pattern == os.path.join(str(folder), 'frame_%06d.png')
        assert sorted(os.listdir(folder)) == ['frame_000001.png', 'frame_000002.png', 'frame_000003.png']
        assert all(os.path.samefile(folder / f'frame_{n:06d}.png', source) for n, source in enumerate(sources, 1))

    def test_vo_enc_2_symlink_when_no_hard_link(self, tmp_path, monkeypatch):
        made = []
        monkeypatch.setattr(os, 'link', _refuse)
        monkeypatch.setattr(os, 'symlink', lambda source, target: made.append((source, target)))
        link_frames(['/m/a.png'], str(tmp_path), '.png')
        assert made == [('/m/a.png', os.path.join(str(tmp_path), 'frame_000001.png'))]

    def test_vo_enc_2_no_link_fails_the_build_and_nothing_is_copied(self, tmp_path, monkeypatch):
        (tmp_path / 'a.png').write_bytes(b'x')
        folder = tmp_path / 'build'
        folder.mkdir()
        monkeypatch.setattr(os, 'link', _refuse)
        monkeypatch.setattr(os, 'symlink', _refuse)
        with pytest.raises(VideoBuildError, match=r'^The frames could not be linked for ffmpeg \(the media folder'):
            link_frames([str(tmp_path / 'a.png')], str(folder), '.png')
        assert os.listdir(folder) == []

    def test_vo_enc_2_a_percent_sign_in_the_build_folder_fails(self, tmp_path):
        with pytest.raises(VideoBuildError, match='pattern'):
            link_frames([], str(tmp_path / '100%'), '.png')


def _refuse(*_args, **_kwargs):
    raise OSError('no links here')


def test_vo_enc_6_one_assembly_semaphore_shared_with_the_sequence_builds():
    assert video_sequence_build._assembly_semaphore is video_assembler._assembly_semaphore
    assert video_assembler._max_concurrent == 2
