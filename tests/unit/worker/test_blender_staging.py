# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staging and removal folders of the Blender folder (#324, #548): undeletable leftovers, the rename wait, the sweep."""
import logging
import os
import threading

import pytest

from shared.blender_sources import DownloadStoppedError
from sethlans_worker_agent import blender_staging
from sethlans_worker_agent.project_archive import owner_lock
from sethlans_worker_agent.tool_manager import ToolManager


def _locks():
    table = {}
    return lambda version: table.setdefault(version, threading.Lock())


def test_a_leftover_that_cannot_be_deleted_does_not_block_an_install_folder(tmp_path, monkeypatch, caplog):
    """#324: every unpack gets its own unique name, so a leftover that stays (a path too long to delete) never
    makes a later ``mkdir`` fail; the failed delete is a warning."""
    first = blender_staging.unique_dir(tmp_path, blender_staging.STAGING_PREFIX, '4.5.8', 'linux-x64')
    first.mkdir()
    monkeypatch.setattr(blender_staging.fs_safe, 'remove_tree', lambda _path: False)
    second = blender_staging.unique_dir(tmp_path, blender_staging.STAGING_PREFIX, '4.5.8', 'linux-x64')
    second.mkdir()
    with caplog.at_level(logging.WARNING):
        assert blender_staging.remove(first) is False
    assert first != second and 'Could not delete' in caplog.text


def test_a_rename_refused_for_over_a_second_then_allowed_succeeds(tmp_path, monkeypatch):
    """#324: the rename is retried for up to 60 s (the shared helper gives up after about 1 s)."""
    monkeypatch.setattr(blender_staging, '_IS_WINDOWS', True)
    (tmp_path / 'a').mkdir()
    real, refusals, waits = os.replace, [4], []

    def replace(source, target):
        if refusals[0]:
            refusals[0] -= 1
            raise PermissionError(5, 'in use')
        real(source, target)
    monkeypatch.setattr(blender_staging.os, 'replace', replace)

    blender_staging.rename_when_free(tmp_path / 'a', tmp_path / 'b', wait=lambda seconds: waits.append(seconds) or False)

    assert (tmp_path / 'b').is_dir() and sum(waits) == 2.0


def test_a_rename_refused_past_the_limit_is_raised(tmp_path, monkeypatch):
    """#324: after the limit the last refusal is raised, not retried for ever."""
    monkeypatch.setattr(blender_staging, '_IS_WINDOWS', True)
    monkeypatch.setattr(blender_staging.os, 'replace', lambda *_a: (_ for _ in ()).throw(PermissionError(5, 'in use')))
    with pytest.raises(PermissionError):
        blender_staging.rename_when_free('a', 'b', wait=lambda _s: False, limit=1.0)


def test_a_refused_rename_off_windows_fails_at_once(monkeypatch):
    """#324: only Windows holds a folder open against a rename; elsewhere a refusal is not waited for."""
    monkeypatch.setattr(blender_staging, '_IS_WINDOWS', False)
    monkeypatch.setattr(blender_staging.os, 'replace', lambda *_a: (_ for _ in ()).throw(PermissionError(13, 'no')))
    waits = []
    with pytest.raises(PermissionError):
        blender_staging.rename_when_free('a', 'b', wait=lambda s: waits.append(s) or False)
    assert waits == []


def test_a_rename_wait_ends_when_stopped(tmp_path, monkeypatch):
    """#324: a set stop event ends the wait with DownloadStoppedError (the install is STOPPED)."""
    monkeypatch.setattr(blender_staging, '_IS_WINDOWS', True)
    monkeypatch.setattr(blender_staging.os, 'replace', lambda *_a: (_ for _ in ()).throw(PermissionError(5, 'in use')))
    with pytest.raises(DownloadStoppedError):
        blender_staging.rename_when_free('a', 'b', wait=lambda _s: True)


def test_the_sweep_is_skipped_when_the_folder_is_held_by_another_process(tmp_path):
    """#324: without the owner lock on the Blender folder nothing is swept (another worker may be unpacking)."""
    leftover = tmp_path / '.extract-4.5.8-linux-x64-0a1b2c3d'
    leftover.mkdir()
    blender_staging.sweep(tmp_path, _locks(), acquire_owner=lambda _folder: False)
    assert leftover.is_dir()
    blender_staging.sweep(tmp_path, _locks(), acquire_owner=lambda _folder: True)
    assert not leftover.exists()


@pytest.fixture
def real_lock():
    yield
    owner_lock.release_for_process()


def test_a_sweep_with_nothing_to_sweep_still_holds_the_folder_lock(tmp_path, real_lock):
    """#324: the owner lock is taken before the folder is listed, so a second worker process cannot take it
    and delete what this one is about to fill."""
    blender_staging.sweep(tmp_path, _locks())
    assert owner_lock.held_for_process(tmp_path)


def test_an_install_into_a_new_folder_holds_the_folder_lock(tmp_path, monkeypatch, real_lock):
    """#324: an install takes the owner lock right after creating the Blender folder; when another process
    holds it the install is FAILED with a clear message."""
    from sethlans_worker_agent import blender_install
    from sethlans_worker_agent.tool_manager import tool_manager_instance
    folder = tmp_path / 'blender'
    monkeypatch.setattr(tool_manager_instance, 'blender_dir', folder)
    monkeypatch.setattr(blender_install, '_version_locks', {})
    monkeypatch.setattr(blender_install, 'current_platform_id', lambda: 'linux-x64')
    monkeypatch.setattr(tool_manager_instance, 'get_blender_executable_path', lambda _v: None)
    monkeypatch.setattr(tool_manager_instance, '_installed_exe_path', lambda _v: None)
    monkeypatch.setattr(blender_install.blender_from_manager, 'fetch', lambda *_a, **_kw: (_ for _ in ()).throw(
        DownloadStoppedError('stop here')))  # the install ends right after taking the lock

    blender_install.install('4.5.8', blocking=True)
    assert owner_lock.held_for_process(folder)

    owner_lock.release_for_process()
    monkeypatch.setattr(blender_staging.owner_lock, 'acquire_for_process', lambda _f: False)
    result = blender_install.install('4.5.8', blocking=True)
    assert result.outcome is blender_install.InstallOutcome.FAILED
    assert result.error == 'The Blender folder is in use by another worker process or cannot be locked.'


@pytest.fixture
def tm(tmp_path, monkeypatch):
    manager = ToolManager()
    manager.blender_dir = tmp_path
    monkeypatch.setattr(manager, '_get_platform_identifier', lambda: 'linux-x64')
    return manager


def test_a_removal_cut_short_leaves_nothing_that_counts_as_installed(tm, tmp_path, monkeypatch, caplog):
    """#548: the folder is renamed to a name the scan ignores before it is deleted; if the delete does not finish
    the version is gone as far as the scan goes, and the sweep clears what is left."""
    install = tmp_path / 'blender-4.5.8-linux-x64'
    install.mkdir()
    monkeypatch.setattr(blender_staging.fs_safe, 'remove_tree', lambda _path: False)  # the quit part-way
    caplog.set_level(logging.WARNING)

    assert tm.remove_blender_version('4.5.8') is True
    assert 'Removed Blender version directory' not in caplog.text

    left = [path.name for path in tmp_path.iterdir()]
    assert len(left) == 1 and left[0].startswith('.removing-4.5.8-linux-x64-')
    assert tm.scan_for_local_blenders() == []
    monkeypatch.undo()
    blender_staging.sweep(tmp_path, _locks(), acquire_owner=lambda _folder: True)
    assert list(tmp_path.iterdir()) == []


def test_a_refused_rename_removes_nothing_and_reports_failure(tm, tmp_path, monkeypatch):
    """#548: when the rename is refused the version stays exactly as it was and the call reports False."""
    install = tmp_path / 'blender-4.5.8-linux-x64'
    install.mkdir()
    (install / 'file').write_bytes(b'x')
    monkeypatch.setattr('sethlans_worker_agent.tool_manager.os.replace',
                        lambda *_a: (_ for _ in ()).throw(PermissionError(5, 'in use')))

    assert tm.remove_blender_version('4.5.8') is False
    assert (install / 'file').is_file()
