# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Where the share is on this computer: the setting, the mount table, and the
UNC text on Windows (UL-SH-1, UL-SH-2, UL-SH-4). Text only, so every case
runs on every system.
"""
import pytest

from sethlans_worker_agent import config_unreal, mount_table, share_files, share_folder
from shared.unreal.unc import validate_unc_dir, validate_unc_path

ROOT = validate_unc_dir(r'\\nas.lan\sethlans')
DEEP_ROOT = validate_unc_dir(r'\\nas.lan\sethlans\film\unreal')
DISK = '25 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw'
SYSTEM_AUTOFS = '34 23 0:31 / /proc/sys/fs/binfmt_misc rw,relatime shared:15 - autofs systemd-1 rw,fd=29,pgrp=1'


def mount(point, source, root='/', fstype='cifs', device='0:61', ident=90, parent=25):
    return f'{ident} {parent} {device} {root} {point} rw,nosuid shared:50 - {fstype} {source} rw,vers=3.1.1,username=x'


@pytest.fixture(autouse=True)
def mounts(monkeypatch):
    """A system without UNC paths, no ``share_folder``; returns the setter of its mount table."""
    monkeypatch.setattr(share_folder, 'native_unc', lambda: False)
    monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', '')
    monkeypatch.setattr(config_unreal, 'CACHE_DIR', '/home/render/data/unreal')

    def table(*lines):
        monkeypatch.setattr(mount_table, 'read', lambda: '\n'.join((DISK, SYSTEM_AUTOFS) + lines) + '\n')
    table()
    return table


def test_windows_gets_the_unc_text_unchanged(monkeypatch):
    """UL-SH-1, UL-WIN-1: neither the setting nor a mount table plays a part there."""
    monkeypatch.setattr(share_folder, 'native_unc', lambda: True)
    monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', '/mnt/elsewhere')
    monkeypatch.setattr(mount_table, 'read', lambda: pytest.fail('read the mount table'))
    path = validate_unc_path(r'\\NAS.lan\sethlans\incoming\Demo.zip')
    assert share_folder.folder_of(path, ROOT) == r'\\nas.lan\sethlans\incoming\Demo.zip'


class TestMountTable:
    """UL-SH-2: the mount that carries the share."""

    @pytest.mark.parametrize('line, root, folder', [
        (mount('/mnt/share', '//nas.lan/sethlans'), ROOT, '/mnt/share'),
        (mount('/mnt/share', '//NAS.LAN/Sethlans', fstype='smb3'), ROOT, '/mnt/share'),
        (mount('/mnt/my\\040share', '//nas.lan/sethlans'), ROOT, '/mnt/my share'),
        (mount('/mnt/share', '//nas.lan/sethlans'), DEEP_ROOT, '/mnt/share/film/unreal'),
        # The kernel repeats the part of the source in the root field when that part is the mounted root.
        (mount('/mnt/film', '//nas.lan/sethlans/film', root='/film'), DEEP_ROOT, '/mnt/film/unreal'),
        (mount('/mnt/film', '//nas.lan/sethlans/film'), DEEP_ROOT, '/mnt/film/unreal'),
        # A bind mount of a folder inside the mounted share.
        (mount('/srv/unreal', '//nas.lan/sethlans', root='/film/unreal'), DEEP_ROOT, '/srv/unreal'),
    ])
    def test_the_mount_that_holds_the_root(self, mounts, line, root, folder):
        mounts(line)
        assert share_folder.locate(root) == share_folder.Located(folder, (0, 61))

    def test_the_longest_match_wins(self, mounts):
        mounts(mount('/mnt/film', '//nas.lan/sethlans', root='/film', device='0:62'),
               mount('/mnt/share', '//nas.lan/sethlans', ident=91))
        assert share_folder.locate(DEEP_ROOT) == share_folder.Located('/mnt/film/unreal', (0, 62))

    def test_two_parts_of_one_file_system_keep_the_source_of_the_first(self, mounts):
        mounts(mount('/mnt/audio', '//nas.lan/sethlans/audio', root='/audio'),
               mount('/mnt/film', '//nas.lan/sethlans/audio', root='/film', ident=91))
        assert share_folder.locate(DEEP_ROOT).folder == '/mnt/film/unreal'

    def test_the_last_entry_of_a_mount_point_is_the_one_on_top(self, mounts):
        mounts(mount('/mnt/share', '//nas.lan/other', device='0:60'),
               mount('/mnt/share', '//nas.lan/sethlans', ident=91, parent=90))
        assert share_folder.locate(ROOT).device == (0, 61)
        mounts(mount('/mnt/share', '//nas.lan/sethlans'),
               mount('/mnt/share', 'tmpfs', fstype='tmpfs', device='0:70', ident=91, parent=90))
        with pytest.raises(share_folder.ShareFolderError):
            share_folder.locate(ROOT)

    def test_a_later_mount_on_a_folder_above_hides_the_share(self, mounts):
        mounts(mount('/mnt/share', '//nas.lan/sethlans'),
               mount('/mnt', 'tmpfs', fstype='tmpfs', device='0:70', ident=91))
        with pytest.raises(share_folder.ShareFolderError, match='^Mount '):
            share_folder.locate(ROOT)

    @pytest.mark.parametrize('line', [
        mount('/mnt/share', '//nas.lan/sethlans', fstype='fuse.smbnetfs'),   # its source is any user's text
        mount('/mnt/share', 'nas.lan:/sethlans', fstype='nfs4'),
        mount('/mnt/part', '//nas.lan/sethlans', root='/film'),              # below the root: files are missing
        mount('/mnt/share', '//nas.lan/sethlans2'),
        mount('/mnt/share', '//other.lan/sethlans'),
        mount('/mnt/share', '//nas.lan/sethlans', device='x:1'),             # the opened folder could not be checked
        '90 25 0:61 / /mnt/share rw - cifs',                                 # cut off
        'nonsense',
    ])
    def test_no_match_names_both_ways_to_fix_it(self, mounts, line):
        """UL-SH-4."""
        mounts(line)
        with pytest.raises(share_folder.ShareFolderError) as caught:
            share_folder.locate(ROOT)
        assert str(caught.value) == r'Mount \\nas.lan\sethlans on this computer, or set share_folder.'

    def test_a_folder_mounted_on_demand_is_named_as_the_cause(self, mounts):
        mounts(mount('/mnt/auto', '/etc/auto.smb', fstype='autofs'))
        with pytest.raises(share_folder.ShareFolderError, match='mounts folders on demand; set share_folder, or mount'):
            share_folder.locate(ROOT)

    def test_no_mount_table(self, monkeypatch):
        """A system without this table (macOS) needs the setting."""
        def missing():
            raise FileNotFoundError(2, 'No such file or directory', mount_table.TABLE)
        monkeypatch.setattr(mount_table, 'read', missing)
        with pytest.raises(share_folder.ShareFolderError, match='set share_folder'):
            share_folder.locate(ROOT)


def test_only_a_share_path_says_where_its_root_ends(monkeypatch):
    """UL-SH-2: a plain UNC text is opened on Windows only."""
    text = r'\\nas.lan\sethlans\film\unreal\Demo.zip'
    path = share_files.SharePath(DEEP_ROOT, validate_unc_path(text))
    assert share_files.target(path) == path
    with pytest.raises(ValueError, match='share root'):
        share_files.target(text)
    monkeypatch.setattr(share_folder, 'native_unc', lambda: True)
    assert share_files.target(text) == share_files.target(path) == text


class TestSetting:
    """UL-SH-2: ``[unreal] share_folder``."""

    def test_the_setting_comes_first_and_stands_for_the_root(self, mounts, monkeypatch):
        mounts(mount('/mnt/share', '//nas.lan/sethlans'))
        monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', '/srv/films/')
        assert share_folder.locate(DEEP_ROOT) == share_folder.Located('/srv/films')
        archive = validate_unc_path(r'\\nas.lan\sethlans\film\unreal\incoming\Demo.zip')
        assert share_folder.folder_of(archive, DEEP_ROOT) == '/srv/films/incoming/Demo.zip'

    @pytest.mark.parametrize('folder, reason', [
        ('/', share_folder.IS_ROOT), ('//', share_folder.IS_ROOT),
        ('srv/films', share_folder.NOT_ABSOLUTE), ('/srv/../home', share_folder.NOT_ABSOLUTE),
        ('/home/render/data/unreal', share_folder.IN_CACHE), ('/home/render/data/unreal/p', share_folder.IN_CACHE),
        ('/home/render', share_folder.HOLDS_CACHE),
    ])
    def test_refused_folders(self, monkeypatch, folder, reason):
        monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', folder)
        with pytest.raises(share_folder.ShareFolderError) as caught:
            share_folder.locate(ROOT)
        assert str(caught.value) == reason

    def test_a_folder_beside_the_cache_is_fine(self, monkeypatch):
        monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', '/home/render/data/unreal-share')
        assert share_folder.locate(ROOT).configured

    def test_it_is_read_from_the_environment_and_only_with_unreal_on(self, monkeypatch):
        monkeypatch.setenv('SETHLANS_UNREAL_SHARE_FOLDER', ' /srv/films ')
        monkeypatch.setenv('SETHLANS_UNREAL_ENABLED', 'true')
        assert config_unreal.load()['SHARE_FOLDER'] == '/srv/films'
        monkeypatch.setenv('SETHLANS_UNREAL_ENABLED', 'false')
        assert config_unreal.load()['SHARE_FOLDER'] == ''
