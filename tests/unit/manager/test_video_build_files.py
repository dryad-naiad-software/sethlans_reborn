# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the video build folders and the move into storage
(video-output spec VO-ENC-1, VO-ENC-3, VO-ENC-7).  The link cases skip where
this machine cannot make a link of that kind.
"""

import os
import re

import pytest

from workers import video_build_files
from workers.video_build_files import (
    BUILD_ROOT, MOVE_FAILED, StoreError, is_same_file, move_into_media, new_build_folder, remove_build_folder,
    remove_build_root,
)

from ._blender_cache_links import make_link

LINK_KINDS = ['junction', 'symlink']


@pytest.fixture
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


def _written(path, data=b'video'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class TestBuildFolder:

    def test_vo_enc_1_a_fresh_folder_under_the_real_media_root_removed_after(self, media):
        name, path = new_build_folder()
        assert re.fullmatch(r'[0-9a-f]{32}', name)
        assert path == os.path.join(os.path.realpath(media), BUILD_ROOT, name) and os.path.isdir(path)
        _written(media / BUILD_ROOT / name / 'out.mp4')
        remove_build_folder(name)
        assert not os.path.lexists(path) and os.path.isdir(media / BUILD_ROOT)

    @pytest.mark.parametrize('kind', LINK_KINDS)
    def test_vo_enc_1_a_linked_build_root_is_refused_and_nothing_made_through_it(self, media, tmp_path, kind):
        elsewhere = tmp_path / 'elsewhere'
        elsewhere.mkdir()
        make_link(kind, media / BUILD_ROOT, elsewhere)
        with pytest.raises(StoreError):
            new_build_folder()
        assert os.listdir(elsewhere) == []

    def test_vo_enc_7_the_whole_build_root_is_removed(self, media):
        _written(media / BUILD_ROOT / ('a' * 32) / 'frame_000001.png')
        _written(media / 'assets' / 'keep.png')
        assert remove_build_root() is True
        assert not (media / BUILD_ROOT).exists() and (media / 'assets' / 'keep.png').exists()

    def test_vo_enc_7_nothing_to_remove_is_fine(self, media):
        assert remove_build_root() is True

    def test_vo_del_6_a_build_root_left_behind_is_a_warning_not_cleared(self, media, mocker):
        """VO-DEL-6 step 1 / VO-ENC-7: when the removal leaves the folder, the log says so (WARNING), never
        "cleared"; the next start retries."""
        mocker.patch.object(video_build_files.media_remove, 'remove_folder', return_value=False)
        log = mocker.patch.object(video_build_files, 'logger')

        assert remove_build_root() is False

        log.warning.assert_called_once_with(mocker.ANY, BUILD_ROOT)
        assert 'not fully cleared' in log.warning.call_args.args[0]
        log.info.assert_not_called()


class TestMoveIntoMedia:

    def test_vo_enc_3_renamed_not_copied_into_new_folders(self, media):
        source = _written(media / BUILD_ROOT / ('b' * 32) / 'out.mp4')
        before = os.stat(source)
        name = 'assets/p/outputs/anim-1/video/anim.mp4'
        assert move_into_media(str(source), name) == (before.st_ino, before.st_dev)
        after = os.stat(media / name)
        assert (after.st_ino, after.st_dev) == (before.st_ino, before.st_dev) and not source.exists()
        assert is_same_file(name, (before.st_ino, before.st_dev))
        os.replace(media / name, media / 'kept.mp4')  # the moved file stays alive, so its id is not reused
        _written(media / name, b'another file')
        assert not is_same_file(name, (before.st_ino, before.st_dev)) and not is_same_file('assets/gone', (1, 1))

    def test_vo_enc_3_an_existing_file_of_that_name_is_replaced(self, media):
        source = _written(media / BUILD_ROOT / ('c' * 32) / 'out.mp4', b'new')
        _written(media / 'assets' / 'v.mp4', b'old')
        move_into_media(str(source), 'assets/v.mp4')
        assert (media / 'assets' / 'v.mp4').read_bytes() == b'new'

    def test_vo_enc_3_a_failed_rename_fails_without_a_copy(self, media, monkeypatch):
        source = _written(media / BUILD_ROOT / ('d' * 32) / 'out.mp4')

        def cross_device(*_args):
            raise OSError(18, 'Invalid cross-device link')
        monkeypatch.setattr(video_build_files, '_replace', cross_device)
        with pytest.raises(StoreError, match=re.escape(MOVE_FAILED)):
            move_into_media(str(source), 'assets/v.mp4')
        assert source.exists() and not (media / 'assets' / 'v.mp4').exists()

    @pytest.mark.parametrize('kind', LINK_KINDS)
    def test_vo_enc_3_a_link_on_the_target_path_is_refused(self, media, tmp_path, kind):
        outside = tmp_path / 'outside'
        outside.mkdir()
        (media / 'assets').mkdir()
        make_link(kind, media / 'assets' / 'p', outside)
        source = _written(media / BUILD_ROOT / ('f' * 32) / 'out.mp4')
        with pytest.raises(StoreError, match=re.escape(MOVE_FAILED)):
            move_into_media(str(source), 'assets/p/video/v.mp4')
        assert source.exists() and os.listdir(outside) == []

    @pytest.mark.parametrize('name', ['assets/../../x.mp4', 'assets/a\\..\\..\\x.mp4', '../x.mp4'],
                             ids=['dotdot', 'backslash', 'parent'])
    def test_vo_enc_3_a_name_outside_the_media_folder_is_refused(self, media, tmp_path, name):
        source = _written(media / BUILD_ROOT / ('e' * 32) / 'out.mp4')
        with pytest.raises(StoreError, match=re.escape(MOVE_FAILED)):
            move_into_media(str(source), name)
        assert source.exists() and not (tmp_path / 'x.mp4').exists()
