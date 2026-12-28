# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Older patch versions of a required Blender series leave the disk (#780).

Version sync and the real ToolManager on a scratch Blender folder; only the download is faked.
"""

from pathlib import Path

import pytest

from sethlans_worker_agent import blender_wait, version_sync
from sethlans_worker_agent.blender_install import InstallOutcome, InstallResult
from sethlans_worker_agent.platform_utils import get_executable_path_for_blender
from sethlans_worker_agent.tool_manager import tool_manager_instance as tm


@pytest.fixture
def blender_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(tm, 'blender_dir', tmp_path / 'blender')
    monkeypatch.setattr(tm, '_scan_cache', None)
    tm.blender_dir.mkdir()
    monkeypatch.setattr(version_sync, '_pending_downloads', [])
    monkeypatch.setattr(version_sync, '_not_removed', set())
    return tm.blender_dir


def _folder(version):
    return f"blender-{version}-{tm._get_platform_identifier()}"


def _put(version):
    exe = Path(get_executable_path_for_blender(tm.blender_dir, _folder(version)))
    exe.parent.mkdir(parents=True)
    exe.touch()
    tm._scan_cache = None


def _on_disk(blender_dir):
    return sorted(path.name for path in blender_dir.iterdir() if path.is_dir())


def _sync(*versions, busy=False):
    required = [{'series': v.rsplit('.', 1)[0], 'version': v} for v in versions]
    version_sync.sync_versions({'required_blender_versions': required}, busy)


def _fake_install(mocker, succeeds=True):
    def install(version, **_kwargs):
        if not succeeds:
            return InstallResult(InstallOutcome.FAILED, error='no')
        _put(version)
        return InstallResult(InstallOutcome.INSTALLED, exe_path='unused')
    return mocker.patch.object(blender_wait.blender_install, 'install', side_effect=install)


def test_upgrade_that_waited_for_a_job_removes_the_old_patch(blender_dir, mocker):
    """#780: the queued install leaves the old patch; the next idle sync removes it."""
    _put('4.5.7')
    _fake_install(mocker)
    _sync('4.5.8', busy=True)
    version_sync.process_pending_downloads()

    _sync('4.5.8')

    assert _on_disk(blender_dir) == [_folder('4.5.8')]


def test_patches_left_by_earlier_upgrades_are_removed(blender_dir):
    """#780: every older patch of a required series goes; other series, newer patches and other folders stay."""
    for version in ('4.5.5', '4.5.9', '4.5.10', '4.5.11', '4.2.1', '4.2.3'):
        _put(version)
    (blender_dir / 'my-own-blender-4.5.1').mkdir()

    _sync('4.5.10', '4.2.3')

    assert _on_disk(blender_dir) == sorted(
        [_folder('4.5.10'), _folder('4.5.11'), _folder('4.2.3'), 'my-own-blender-4.5.1'])


def test_old_patch_stays_while_a_job_runs(blender_dir):
    """#780: nothing is removed while a job is running or claimed."""
    _put('4.5.7')
    _put('4.5.8')

    _sync('4.5.8', busy=True)

    assert _on_disk(blender_dir) == [_folder('4.5.7'), _folder('4.5.8')]


def test_old_patch_stays_when_the_new_one_failed_to_install(blender_dir, mocker):
    """#780: a failed upgrade keeps the old patch."""
    _put('4.5.7')
    _fake_install(mocker, succeeds=False)

    _sync('4.5.8')

    assert _on_disk(blender_dir) == [_folder('4.5.7')]


@pytest.mark.parametrize('not_usable', ['no executable', 'being installed'])
def test_old_patch_stays_while_the_new_one_is_not_usable(blender_dir, mocker, not_usable):
    """#780: a folder of the new patch alone is not enough to remove the old one."""
    _put('4.5.7')
    if not_usable == 'no executable':
        (blender_dir / _folder('4.5.8')).mkdir()
    else:
        _put('4.5.8')
        mocker.patch.object(tm, '_downloading_versions', {'4.5.8'})
    _fake_install(mocker, succeeds=False)

    _sync('4.5.8')

    assert _folder('4.5.7') in _on_disk(blender_dir)


def test_two_required_patches_of_one_series_both_stay(blender_dir):
    """#780: a version that is itself required is never an old patch."""
    _put('4.5.7')
    _put('4.5.8')

    _sync('4.5.7', '4.5.8')

    assert _on_disk(blender_dir) == [_folder('4.5.7'), _folder('4.5.8')]


def test_old_patch_held_by_a_benchmark_goes_once_released(blender_dir):
    """#780: a version in use outside the job list (benchmark) is refused by the delete, and goes later."""
    _put('4.5.7')
    _put('4.5.8')
    tm.acquire_version('4.5.7')
    try:
        _sync('4.5.8')
        assert _folder('4.5.7') in _on_disk(blender_dir)
    finally:
        tm.release_version('4.5.7')

    _sync('4.5.8')

    assert _on_disk(blender_dir) == [_folder('4.5.8')]


def test_version_required_again_before_the_worker_is_idle_stays(blender_dir, mocker):
    """#781: what was unrequired during a job is judged again by the current answer."""
    _put('3.6.5')
    _put('4.5.8')
    install = _fake_install(mocker)
    _sync('4.5.8', busy=True)

    _sync('4.5.8', '3.6.5')

    assert _on_disk(blender_dir) == [_folder('3.6.5'), _folder('4.5.8')]
    install.assert_not_called()

    _sync('4.5.8')
    assert _on_disk(blender_dir) == [_folder('4.5.8')]  # still not required once idle: it goes


def test_removal_that_fails_is_tried_once_until_the_version_is_required_again(blender_dir, mocker):
    """#780: a delete that cannot succeed is not repeated at every heartbeat."""
    _put('4.5.7')
    _put('4.5.8')
    remove = mocker.patch.object(tm, 'remove_blender_version', return_value=False)

    _sync('4.5.8')
    _sync('4.5.8')
    remove.assert_called_once_with('4.5.7')

    _sync('4.5.7', '4.5.8')
    _sync('4.5.8')
    assert remove.call_count == 2
