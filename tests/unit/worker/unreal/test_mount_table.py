# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The kernel's mount table read by the worker (#749, UL-ENG-3)."""
import pytest

from sethlans_worker_agent.unreal_executor import mount_table, posix_facts

from ._posix_fakes import ROOT_DISK, mount_line


def kind(text, path):
    return mount_table.fs_type(mount_table.parse(text), path)


@pytest.mark.parametrize('lines, path, expected', [
    ([], '/srv/ue', 'ext4'),
    ([(30, 22, '/srv', 'xfs')], '/srv/ue', 'xfs'),
    ([(30, 22, '/srv', 'xfs')], '/srvx/ue', 'ext4'),                                       # not a prefix by letters
    ([(30, 22, '/srv', 'nfs4'), (31, 30, '/srv', 'xfs')], '/srv/ue', 'xfs'),               # mounted on top
    ([(30, 22, '/srv', 'ext4'), (31, 30, '/srv/ue', 'xfs'), (32, 30, '/srv', 'nfs4')], '/srv/ue', 'nfs4'),
    ([(31, 30, '/srv/ue', 'xfs'), (30, 22, '/srv', 'btrfs')], '/srv/ue', 'xfs'),           # listed child first
    ([(30, 22, '/net', 'autofs'), (31, 30, '/net/nas', 'nfs')], '/net/other', 'autofs'),
    ([(30, 22, '/my\\040disk', 'xfs')], '/my disk/ue', 'xfs'),
    ([(30, 22, '/srv', 'fuse.sshfs')], '/srv/ue', 'fuse.sshfs'),
], ids=['root', 'mount', 'other-name', 'stacked', 'hidden-below', 'order', 'autofs', 'space', 'fuse'])
def test_the_visible_mount_decides(lines, path, expected):
    """UL-ENG-3: the walk by parent ids, not the longest matching text."""
    assert kind(ROOT_DISK + ''.join(mount_line(*line) for line in lines), path) == expected


@pytest.mark.parametrize('text', ['', 'rubbish\n', '22 1 8:1 / /srv rw - ext4 /dev/sda1 rw\n', '22 1 8:1 / / rw\n'],
                         ids=['empty', 'rubbish', 'no-root', 'cut'])
def test_a_table_that_does_not_say_gives_unknown(text):
    """UL-ENG-3: unknown is never taken for local."""
    assert kind(text, '/srv') == 'unknown' and 'unknown' not in mount_table.PASSABLE_TYPES


def test_a_carriage_return_in_a_folder_name_starts_no_line(tmp_path, monkeypatch):
    """UL-ENG-3, #749: whoever may mount something could else write a line of his own into the table."""
    forged = f'/net/x\r{mount_line(40, 22, "/srv", "ext4").rstrip()}'
    table = tmp_path / 'mountinfo'
    table.write_bytes((ROOT_DISK + mount_line(30, 22, '/srv', 'nfs4') + mount_line(31, 22, forged, 'fuse')).encode())
    monkeypatch.setattr(posix_facts, 'MOUNTINFO', str(table))
    assert kind(posix_facts.PosixFacts().mountinfo(), '/srv/ue') == 'nfs4'
