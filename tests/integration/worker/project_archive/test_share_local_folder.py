# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The share read through a local folder, with real files and links (#750:
UL-SH-1..5, UL-SEC-3). The folder is under ``tmp_path``; no test depends on
file permissions, so the results are the same for root.
"""
import os

import pytest

from sethlans_worker_agent import config_unreal, mount_table, share_files, share_folder, share_posix
from sethlans_worker_agent.project_archive import eviction, overlay, share_copy, workspace
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.errors import (
    ArchiveError, ArchivePinMismatchError, OverlayPinMismatchError, ShareUnavailableError, UnsafeOverlayError,
)
from sethlans_worker_agent.project_archive.reachability import Reachability
from shared.unreal.unc import validate_unc_path

from . import _helpers as h

pytestmark = pytest.mark.skipif(os.open not in os.supports_dir_fd,
                                reason='this system cannot open a file below an opened folder')

ARCHIVE = 'incoming/Demo.zip'


@pytest.fixture()
def share(tmp_path, monkeypatch):
    """``<tmp>/share`` set as ``share_folder``, with an archive and an overlay; its path."""
    root = tmp_path / 'share'
    (root / 'incoming').mkdir(parents=True)
    h.make_zip(root / ARCHIVE)
    (root / 'fixes' / 'Config').mkdir(parents=True)
    (root / 'fixes' / 'Config' / 'DefaultEngine.ini').write_bytes(b'[Fixed]\n')
    monkeypatch.setattr(share_folder, 'native_unc', lambda: False)
    monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', str(root))
    monkeypatch.setattr(config_unreal, 'CACHE_DIR', str(tmp_path / 'uecache'))
    share_files.reset_for_tests()
    yield root
    share_files.reset_for_tests()


@pytest.fixture()
def outside(tmp_path):
    """A folder beside the share with an archive and an overlay file of the same names."""
    folder = tmp_path / 'outside'
    (folder / 'Config').mkdir(parents=True)
    (folder / 'Config' / 'DefaultEngine.ini').write_bytes(b'secret')
    h.make_zip(folder / 'Demo.zip')
    return folder


def share_path(relpath):
    return share_files.SharePath(h.SHARE_ROOT, validate_unc_path('\\\\nas.lan\\sethlans\\' + relpath.replace('/', '\\')))


def copy(cache, pin, relpath=ARCHIVE, reserve=None):
    return share_copy.copy_archive(share_path(relpath), cache.layout.downloads, pin, Abort(), max_bytes=h.GIB,
                                   stall_seconds=5.0, poll_seconds=0.02,
                                   reserve=reserve or (lambda size: eviction.reserve(cache, size)))


def stage(cache, relpath='fixes', pin='0' * 64):
    return overlay.stage_overlay(share_path(relpath), cache.layout.overlay_dir(42, 'abcdef01'), pin, Abort(),
                                 reserve=lambda size: eviction.reserve(cache, size), digest_fn=h.spec_digest,
                                 stall_seconds=5.0, poll_seconds=0.02)


def reachable(relpath, kind='file'):
    state = type('State', (), {'root': h.SHARE_ROOT, 'reachable': True})()
    return Reachability(5.0, state_fn=lambda: state).check(h.SHARE_ROOT, relpath, kind)


def case_matters(folder) -> bool:
    (folder / 'probe-a').write_bytes(b'')
    return not (folder / 'PROBE-A').exists()


def test_a_project_is_read_through_the_folder_and_recorded_as_unc(tmp_path, share):
    """UL-SH-1: the workspace with its production defaults; every record keeps the UNC path."""
    cache = h.make_cache(tmp_path)
    request = workspace.ArchiveRequest(
        job_id=42, attempt='1a2b3c4d', share_root=h.SHARE_ROOT, archive_relpath=ARCHIVE,
        archive_sha256=h.sha256_file(share / ARCHIVE), uproject_relpath='Demo/Demo.uproject', overlay_relpath='fixes',
        overlay_sha256=h.spec_digest(share / 'fixes'))
    state = type('State', (), {'root': h.SHARE_ROOT, 'reachable': True})()
    ready = workspace.prepare_workspace(cache, request, limits=h.limits(), digest_fn=h.spec_digest,
                                        reachability=Reachability(5.0, state_fn=lambda: state))
    assert (ready.working_copy.project_dir / 'Config' / 'DefaultEngine.ini').read_bytes() == b'[Fixed]\n'
    assert str(share) not in repr(ready.summary)
    records = [path.read_text(encoding='utf-8') for path in cache.layout.root.rglob('*.json')]
    assert records and not any(str(share) in text for text in records)
    ready.finish()


def test_only_a_file_that_had_its_checksum_proves_the_folder(tmp_path, share):
    """UL-SH-7: a wrong archive or overlay does not; a right one does."""
    cache = h.make_cache(tmp_path)
    with pytest.raises(ArchivePinMismatchError):
        copy(cache, '0' * 64)
    with pytest.raises(OverlayPinMismatchError):
        stage(cache)
    assert not share_files.folder_proven()
    copy(cache, h.sha256_file(share / ARCHIVE))
    assert share_files.folder_proven()
    share_files.reset_for_tests()
    overlay.stage_overlay(share_path('fixes'), cache.layout.overlay_dir(43, 'abcdef01'), h.spec_digest(share / 'fixes'),
                          Abort(), reserve=lambda size: eviction.reserve(cache, size), digest_fn=h.spec_digest,
                          stall_seconds=5.0, poll_seconds=0.02)
    assert share_files.folder_proven()


@pytest.mark.skipif(not os.path.exists(mount_table.TABLE), reason='this system has no such mount table')
def test_the_mount_table_of_this_system_is_understood():
    """UL-SH-2: the real file, not a copy of its format."""
    mounts = mount_table.parse(mount_table.read())
    assert '/' in [mount.point for mount in mounts if mount.device and mount_table.is_visible(mounts, mount)]


class TestLinks:
    """UL-SH-3: a link is followed only while it stays inside the share."""

    def test_a_link_inside_the_share_is_followed(self, tmp_path, share):
        (share / 'latest').symlink_to(share / 'incoming', target_is_directory=True)
        assert reachable('latest/Demo.zip') is True
        assert copy(h.make_cache(tmp_path), h.sha256_file(share / ARCHIVE), 'latest/Demo.zip').path.is_file()

    @pytest.mark.parametrize('link, target, relpath', [
        ('incoming/Out.zip', 'Demo.zip', 'incoming/Out.zip'), ('out', '.', 'out/Demo.zip')])
    def test_a_link_that_leaves_the_share_is_refused(self, tmp_path, share, outside, link, target, relpath):
        (share / link).symlink_to(outside / target)
        assert reachable(relpath) is False
        with pytest.raises(ArchiveError, match='The archive path on the share leads outside the share') as caught:
            copy(h.make_cache(tmp_path), '0' * 64, relpath)
        assert str(tmp_path) not in str(caught.value)

    def test_an_overlay_folder_is_never_a_link(self, tmp_path, share):
        (share / 'linked').symlink_to(share / 'fixes', target_is_directory=True)
        assert reachable('fixes', 'dir') is True and reachable('linked', 'dir') is False
        with pytest.raises(UnsafeOverlayError, match='symlink or junction'):
            stage(h.make_cache(tmp_path), 'linked')

    @pytest.mark.parametrize('swapped', [ARCHIVE, 'incoming'])
    def test_a_name_swapped_for_a_link_after_the_check_is_not_read(self, tmp_path, share, outside, monkeypatch, swapped):
        real_find = share_posix.find

        def find_then_swap(*args, **kwargs):
            found = real_find(*args, **kwargs)
            (share / swapped).rename(tmp_path / 'moved')
            (share / swapped).symlink_to(outside if swapped == 'incoming' else outside / 'Demo.zip')
            return found
        monkeypatch.setattr(share_posix, 'find', find_then_swap)
        cache = h.make_cache(tmp_path)
        with pytest.raises(ArchiveError, match='was replaced while it was opened'):
            copy(cache, '0' * 64)
        assert list(cache.layout.downloads.iterdir()) == []

    def test_an_overlay_file_swapped_for_a_link_after_the_walk_is_not_read(self, tmp_path, share, outside):
        cache = h.make_cache(tmp_path)

        def swap_then_reserve(size):
            (share / 'fixes' / 'Config').rename(tmp_path / 'moved')
            (share / 'fixes' / 'Config').symlink_to(outside / 'Config', target_is_directory=True)
            return eviction.reserve(cache, size)
        with pytest.raises(UnsafeOverlayError, match="'Config/DefaultEngine.ini' on the share was replaced"):
            overlay.stage_overlay(share_path('fixes'), cache.layout.overlay_dir(42, 'abcdef01'), '0' * 64, Abort(),
                                  reserve=swap_then_reserve, stall_seconds=5.0, poll_seconds=0.02)


def test_check_and_copy_use_the_file_that_was_opened_first(tmp_path, share):
    """UL-SH-3: another file put under the name after the check is never read."""
    cache, pin = h.make_cache(tmp_path), h.sha256_file(share / ARCHIVE)

    def replace_then_reserve(size):
        (share / ARCHIVE).unlink()
        (share / ARCHIVE).write_bytes(b'x' * size)
        return eviction.reserve(cache, size)
    assert copy(cache, pin, reserve=replace_then_reserve).sha256 == pin


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='this system has no named pipes')
def test_a_named_pipe_is_refused_and_never_waited_for(tmp_path, share):
    """UL-SH-3: only a regular file is read."""
    os.mkfifo(share / 'incoming' / 'Pipe.zip')
    assert reachable('incoming/Pipe.zip') is False
    with pytest.raises(ArchiveError, match='is not a regular file'):
        copy(h.make_cache(tmp_path), '0' * 64, 'incoming/Pipe.zip')


class TestNames:
    """UL-SH-5: exactly, else the single match without case."""

    def test_a_single_match_without_case(self, tmp_path, share):
        assert reachable('Incoming/DEMO.zip') is True
        assert copy(h.make_cache(tmp_path), h.sha256_file(share / ARCHIVE), 'Incoming/DEMO.zip').path.is_file()

    def test_two_matches_are_refused_and_the_exact_name_still_works(self, tmp_path, share):
        if not case_matters(tmp_path):
            pytest.skip('this file system does not tell names apart by case')
        h.make_zip(share / 'incoming' / 'DEMO.zip', files={'Other/Other.uproject': b'{}'})
        cache = h.make_cache(tmp_path)
        assert copy(cache, h.sha256_file(share / ARCHIVE)).path.is_file()
        assert reachable('incoming/demo.zip') is False
        with pytest.raises(ArchiveError, match='2 names differ from it only by case'):
            copy(cache, '0' * 64, 'incoming/demo.zip')

    def test_a_folder_too_large_to_look_through(self, tmp_path, share, monkeypatch):
        if not case_matters(tmp_path):
            pytest.skip('this file system does not tell names apart by case')
        (share / 'incoming' / 'Second.zip').write_bytes(b'')
        monkeypatch.setattr(share_posix, 'MAX_ENTRIES', 1)
        with pytest.raises(ArchiveError, match='more than 1 entries'):
            copy(h.make_cache(tmp_path), '0' * 64, 'incoming/demo.zip')

    def test_a_missing_file_is_named_relative_to_the_share(self, tmp_path, share):
        with pytest.raises(ShareUnavailableError, match='No such file or directory: incoming/None.zip') as caught:
            copy(h.make_cache(tmp_path), '0' * 64, 'incoming/None.zip')
        assert str(tmp_path) not in str(caught.value)


class TestRoot:
    """UL-SH-2, UL-SH-4: the probe of the share root."""

    def test_a_folder_with_files_is_reachable_and_an_empty_one_is_not(self, tmp_path, share, monkeypatch):
        assert share_files.check_root(h.SHARE_ROOT) == (True, '')
        (tmp_path / 'empty').mkdir()
        monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', str(tmp_path / 'empty'))
        ok, reason = share_files.check_root(h.SHARE_ROOT)
        assert not ok and 'is empty. Mount \\\\nas.lan\\sethlans there' in reason and str(tmp_path) not in reason

    def test_a_missing_folder_is_not_named(self, tmp_path, share, monkeypatch):
        monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', str(tmp_path / 'gone'))
        assert share_files.check_root(h.SHARE_ROOT) == (False, 'FileNotFoundError: No such file or directory')

    def test_a_link_to_the_cache_folder_is_refused(self, tmp_path, share, monkeypatch):
        h.new_cache_root(tmp_path)
        (tmp_path / 'link').symlink_to(tmp_path / 'uecache', target_is_directory=True)
        monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', str(tmp_path / 'link'))
        assert share_files.check_root(h.SHARE_ROOT) == (False, share_folder.IN_CACHE)

    def test_a_mount_is_used_only_when_its_own_file_system_answers(self, share, monkeypatch):
        """Another file system on top of the mount shows by the device number of the opened folder."""
        device = os.stat(share).st_dev
        major, minor = os.major(device), os.minor(device)
        monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', '')

        def table(minor_number):
            text = ('25 1 8:1 / / rw - ext4 /dev/sda1 rw\n'
                    f'90 25 {major}:{minor_number} / {share} rw - cifs //nas.lan/sethlans rw\n')
            monkeypatch.setattr(mount_table, 'read', lambda: text)
        table(minor)
        assert share_files.check_root(h.SHARE_ROOT) == (True, '')
        table(minor + 1)
        ok, reason = share_files.check_root(h.SHARE_ROOT)
        assert not ok and 'covered by another file system' in reason and str(share) not in reason
