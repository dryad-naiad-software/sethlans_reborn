# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The free space that uploads leave on the manager's disk: which reserve counts for which body."""
from types import SimpleNamespace

import pytest

from sethlans_manager import disk_reserve
from sethlans_manager.body_limits import GIB, MIB

SCENE, OUTPUT, RESULT = '/api/assets/', '/api/jobs/7/upload_output/', '/api/jobs/7/piece-result/'


@pytest.fixture
def disks(monkeypatch, settings):
    """The temporary and the data folder on two disks; the test sets the free bytes of each, or ``one_disk``."""
    settings.FILE_UPLOAD_TEMP_DIR = 'data'
    found = SimpleNamespace(free={'temp': 100 * GIB, 'data': 100 * GIB}, one_disk=False, temp_size=100 * GIB)
    monkeypatch.setattr(disk_reserve.tempfile, 'gettempdir', lambda: 'temp')
    monkeypatch.setattr(disk_reserve.shutil, 'disk_usage', lambda _folder: SimpleNamespace(total=found.temp_size))
    monkeypatch.setattr(disk_reserve, '_same_disk', lambda _first, _second: found.one_disk)
    monkeypatch.setattr(disk_reserve, 'free_bytes', lambda folder: found.free[folder])
    return found


@pytest.mark.parametrize('path, reserve', [(SCENE, 5 * GIB), (OUTPUT, GIB)])
def test_a_result_still_fits_when_a_scene_no_longer_does(disks, path, reserve):
    """The size counts, up to the reserve exactly; a finished render has the smaller reserve."""
    disks.free['data'] = reserve + 3 * GIB
    assert disk_reserve.body_refusal(path, 3 * GIB) is None
    refusal = disk_reserve.body_refusal(path, 3 * GIB + 1)
    status, headers, body = refusal.to_response()
    assert (status, dict(headers)['Retry-After']) == ('507 Insufficient Storage', '60')
    assert b'"disk_full"' in body


def test_two_copies_on_one_disk_need_twice_the_room(disks):
    """The body and the files in it are both on the disk for a moment."""
    disks.one_disk = True
    disks.free['data'] = 5 * GIB + 6 * GIB - 1
    assert disk_reserve.body_refusal(SCENE, 3 * GIB) is not None
    disks.free['data'] += 1
    assert disk_reserve.body_refusal(SCENE, 3 * GIB) is None


@pytest.mark.parametrize('size, reserve', [(100 * GIB, GIB), (2000 * MIB, 100 * MIB)], ids=['large', 'small'])
def test_a_temporary_disk_of_its_own_keeps_less(disks, size, reserve):
    """1 GiB, or 5 % of a small disk: a folder in memory has no room for the data disk's reserve."""
    disks.temp_size, disks.free['temp'] = size, reserve + 500 * MIB
    assert disk_reserve.body_refusal(SCENE, 500 * MIB) is None
    assert disk_reserve.body_refusal(SCENE, 500 * MIB + 1) is not None


@pytest.mark.parametrize('free', [None, OSError('gone')])
def test_an_unreadable_disk_refuses_nothing(disks, monkeypatch, free):
    def _read(_folder):
        if isinstance(free, Exception):
            raise free
        return free
    monkeypatch.setattr(disk_reserve, 'free_bytes', _read)
    assert disk_reserve.body_refusal(SCENE, 10 * GIB) is None


def test_a_json_result_always_passes(disks):
    """A finished piece is closed also on a full disk: its frames are stored already."""
    disks.free['data'] = 0
    assert disk_reserve.body_refusal(RESULT, MIB) is None


def test_a_file_system_without_a_size_is_not_a_full_one(mocker, tmp_path):
    usage = mocker.patch('shared.data_folder.shutil.disk_usage', return_value=SimpleNamespace(total=0, free=0))
    assert disk_reserve.free_bytes(tmp_path) is None
    usage.return_value = SimpleNamespace(total=10, free=0)
    assert disk_reserve.free_bytes(tmp_path) == 0
