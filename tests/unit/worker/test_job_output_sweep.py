# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#552: leftover job folders in the worker's output folder are removed at start."""
import logging
import os

import pytest

from sethlans_worker_agent import job_output, job_output_sweep
from tests.unit.shared._data_folder_helpers import make_link

NOW = 1_800_000_000.0
DAY = 86400


@pytest.fixture()
def out_dir(mocker, tmp_path):
    root = tmp_path / 'output'
    root.mkdir()
    mocker.patch('sethlans_worker_agent.config.WORKER_OUTPUT_DIR', str(root))
    mocker.patch('sethlans_worker_agent.job_output_sweep.owner_lock.acquire_for_process', return_value=True)
    return root


def _job_folder(root, name, age_days=8, filename='render_0001.png'):
    """A job folder whose newest content is ``age_days`` old."""
    folder = root / name
    folder.mkdir()
    file = folder / filename
    file.write_bytes(b'png')
    stamp = NOW - age_days * DAY
    os.utime(file, (stamp, stamp))
    os.utime(folder, (stamp, stamp))
    return folder


def _sweep():
    return job_output_sweep.sweep_output_dir(now=lambda: NOW)


def test_leftover_job_folder_older_than_the_limit_is_removed(out_dir):
    """#552: an old job folder (a kept file too) goes, with its files."""
    a = _job_folder(out_dir, '12')
    b = _job_folder(out_dir, '345', age_days=30)
    assert _sweep() == 2
    assert not a.exists() and not b.exists()


def test_kept_file_stays_until_it_is_older_than_the_limit(out_dir):
    """#552: the folder stays while its newest content is younger than KEEP_DAYS, by the newest file inside."""
    assert job_output.KEEP_DAYS == 7
    young = _job_folder(out_dir, '1', age_days=6)
    mixed = _job_folder(out_dir, '2', age_days=30)
    sub = mixed / 'deep'
    sub.mkdir()
    new_file = sub / 'new.png'
    new_file.write_bytes(b'x')
    stamp = NOW - 1 * DAY
    os.utime(new_file, (stamp, stamp))
    os.utime(sub, (stamp, stamp))
    old = _job_folder(out_dir, '3', age_days=8)
    assert _sweep() == 1
    assert young.exists() and mixed.exists() and not old.exists()


def test_entries_not_named_like_job_folders_are_untouched(out_dir):
    """#552: only the numeric job folders the worker makes are touched."""
    keep_dir = _job_folder(out_dir, 'my-renders', age_days=99)
    plain_file = out_dir / '99'
    plain_file.write_text('not a folder')
    os.utime(plain_file, (NOW - 99 * DAY,) * 2)
    note = out_dir / 'notes.txt'
    note.write_text('x')
    assert _sweep() == 0
    assert keep_dir.exists() and plain_file.exists() and note.exists()


def test_missing_output_folder_is_fine(mocker, tmp_path):
    """#552: no output folder yet is not an error."""
    mocker.patch('sethlans_worker_agent.config.WORKER_OUTPUT_DIR', str(tmp_path / 'nope'))
    assert _sweep() == 0


def test_link_to_outside_folder_is_removed_not_followed(out_dir, tmp_path):
    """#552: a link (junction on Windows) named like a job folder is removed itself; its target stays."""
    target = tmp_path / 'elsewhere'
    target.mkdir()
    precious = target / 'keep.txt'
    precious.write_text('keep')
    link = make_link(out_dir / '5', target)
    assert _sweep() == 1
    assert not os.path.lexists(link)
    assert precious.read_text() == 'keep'


def test_second_worker_process_removes_nothing(out_dir, mocker, caplog):
    """#552: another worker process holding the output folder's lock keeps its job folders safe."""
    mocker.patch('sethlans_worker_agent.job_output_sweep.owner_lock.acquire_for_process', return_value=False)
    running = _job_folder(out_dir, '7', age_days=30)
    with caplog.at_level(logging.INFO, logger='sethlans_worker_agent.job_output_sweep'):
        assert _sweep() == 0
    assert running.exists()
    assert 'another worker process' in caplog.text


def test_failing_delete_is_logged_and_the_sweep_goes_on(out_dir, mocker, caplog):
    """#552: a locked file is logged and skipped; the next folder is still removed, nothing raises."""
    locked = _job_folder(out_dir, '1', filename='locked.png')
    free = _job_folder(out_dir, '2')
    real_unlink = os.unlink

    def unlink(path, *args, **kwargs):
        if str(path).endswith('locked.png'):
            raise OSError('file is locked')
        return real_unlink(path, *args, **kwargs)

    mocker.patch('sethlans_worker_agent.project_archive.fs_safe.os.unlink', side_effect=unlink)
    with caplog.at_level(logging.WARNING):
        assert _sweep() == 1
    assert locked.exists() and not free.exists()
    assert 'file is locked' in caplog.text


def test_unreadable_output_folder_is_logged_not_raised(out_dir, mocker, caplog):
    """#552: a folder that cannot be listed is logged; start-up continues."""
    mocker.patch('sethlans_worker_agent.job_output_sweep.os.scandir', side_effect=PermissionError('denied'))
    with caplog.at_level(logging.WARNING, logger='sethlans_worker_agent.job_output_sweep'):
        assert _sweep() == 0
    assert 'denied' in caplog.text
