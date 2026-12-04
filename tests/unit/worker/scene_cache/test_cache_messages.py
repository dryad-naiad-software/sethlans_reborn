# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Messages of the shared cache code (Unreal review UC3-2, UC3-3; security review M5; Blender scenes
SC-WK-5, test 20a).

Unreal keeps its wording word for word; the scene cache's messages name the scene cache; no job error
carries a local path, and where a cause held one, the worker's WARNING line keeps it.
"""
import logging
import os
from pathlib import Path

import pytest

from sethlans_worker_agent.project_archive import fs_safe, owner_lock, recovery, safe_extract, volume_ledger
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.cache import ArchiveCache, CacheLimits
from sethlans_worker_agent.project_archive.cache_root import PreparedCacheDir
from sethlans_worker_agent.project_archive.errors import (
    ArchiveChangedError, CacheKeyCollisionError, CacheUnavailableError, InsufficientDiskError, WorkingCopyError,
)
from sethlans_worker_agent.project_archive.layout import CacheLayout
from sethlans_worker_agent.project_archive.volume_ledger import VolumeLedger
from sethlans_worker_agent.project_archive.working_tree import ScenePathTooLongError
from sethlans_worker_agent.scene_cache import SceneError
from sethlans_worker_agent.scene_cache.acquire import acquire, error_message
from sethlans_worker_agent.scene_cache.errors import SceneDownloadError
from sethlans_worker_agent.scene_cache.root import SceneCache
from shared import owner_only_acl
from tests.unit.shared._data_folder_helpers import make_link

from ._world import BLEND, DiskUsage, LocalFetch, asset, make_scene_cache

GIB = 1024 ** 3
LIMITS = CacheLimits(100 * GIB, GIB)


def _big_disk(_path):
    return DiskUsage(10 ** 13, 0, 10 ** 12)


@pytest.mark.parametrize('label, expected', [
    (None, 'Unreal archive'), ('Scene cache entry', 'Scene cache entry'),
], ids=['unreal-wording-kept', 'scene'])
def test_the_cached_log_line_keeps_unreal_wording(tmp_path, caplog, label, expected):
    """UC3-2: Unreal still logs "Unreal archive <key> cached"; the scene cache names itself."""
    root = tmp_path / 'c'
    owner_only_acl.create_owner_only_dir(root)
    layout = CacheLayout(root)
    layout.ensure_children()
    kwargs = {} if label is None else {'entry_label': label, 'name': 'Scene cache'}
    sc = SceneCache(archive=ArchiveCache(layout, LIMITS, disk_usage=_big_disk, volume=VolumeLedger(), **kwargs),
                    stall_seconds=5.0)
    caplog.set_level(logging.INFO, logger='sethlans_worker_agent.project_archive.populate')

    with acquire(asset(BLEND, 'blend'), 1, Abort(), scene_cache=sc, fetch_factory=LocalFetch(BLEND)) as scene:
        key = scene.sha256[:16]

    assert f"{expected} {key} cached (copy " in caplog.text


@pytest.fixture
def root(tmp_path):
    path = tmp_path / 'cache'
    owner_only_acl.create_owner_only_dir(path)
    assert owner_lock.acquire_for_process(path)
    return path


def _stuck_work_dir(root, monkeypatch):
    CacheLayout(root).ensure_children()
    (root / 'w' / 'held').mkdir()
    real = fs_safe.remove_tree
    monkeypatch.setattr(recovery.fs_safe, 'remove_tree', lambda path: False if 'held' in str(path) else real(path))


@pytest.mark.parametrize('name, reason', [
    ('Unreal cache', 'could not clear Unreal working directories (orphaned process?)'),
    ('Scene cache', 'could not clear scene working directories (orphaned process?)'),
], ids=['unreal-word-for-word', 'scene'])
def test_recovery_reasons_are_built_from_the_cache_name(root, monkeypatch, name, reason):
    """UC3-3: the scene cache never reports "Unreal"; Unreal's text is unchanged."""
    _stuck_work_dir(root, monkeypatch)

    result = recovery.recover(PreparedCacheDir(root, True), LIMITS, keep_job_logs=0, disk_usage=_big_disk, name=name)

    assert result.cache is None and result.reason == reason
    if name == 'Unreal cache':
        assert recovery.WORK_REASON == reason


def test_an_unreadable_volume_has_its_own_reason(root, monkeypatch):
    """UC3-3: the volume-ledger failure is not reported as "could not clear ... working directories"."""
    def gone(_root):
        raise FileNotFoundError('no such folder')
    monkeypatch.setattr(volume_ledger, 'for_root', gone)

    result = recovery.recover(PreparedCacheDir(root, True), LIMITS, keep_job_logs=0, disk_usage=_big_disk)

    assert result.cache is None
    assert result.reason == "the cache folder's volume could not be read (FileNotFoundError)"


def test_recovery_registers_the_cache_and_a_reopen_replaces_it(root):
    """D11: the opened cache joins its volume's list; opening the root again replaces it."""
    first = recovery.recover(PreparedCacheDir(root, True), LIMITS, keep_job_logs=0, disk_usage=_big_disk).cache
    second = recovery.recover(PreparedCacheDir(root, True), LIMITS, keep_job_logs=0, disk_usage=_big_disk).cache

    assert volume_ledger.for_root(root).others(None) == [second] and first is not second


ROOT_TEXT = str(Path('C:/Users/someone/AppData/Local/Sethlans/worker/scenes'))


def _escaped_entry():
    """The error ``safe_extract``'s containment check raises for an entry that resolves outside (r2-L1)."""
    root_real = os.path.normcase(os.path.realpath(os.path.join(ROOT_TEXT, 'p', 'tree')))
    parent = os.path.join(ROOT_TEXT, 'elsewhere')
    try:
        safe_extract._assert_inside(root_real, parent, os.path.join(parent, 'a.png'), {}, 'shot/a.png')
    except Exception as exc:  # noqa: BLE001 - the raised error is the case's input
        return exc
    raise AssertionError('the containment check did not raise')


@pytest.mark.parametrize('exc, expected', [
    (CacheUnavailableError(f"{ROOT_TEXT} is a symlink or junction"),
     'Scene cache unavailable: a cache folder failed its owner or link check'),
    (WorkingCopyError("Cannot clear Unreal working copy; orphaned process may hold files."),
     'Scene cache unavailable: WorkingCopyError'),
    (CacheKeyCollisionError('0123456789abcdef'), 'Scene cache unavailable: CacheKeyCollisionError'),
    (ArchiveChangedError(f"{ROOT_TEXT} changed"), 'Scene download failed: the scene changed while it was copied'),
    (PermissionError(13, 'Access is denied', ROOT_TEXT), 'Scene cache unavailable: Access is denied'),
    (OSError(f"{ROOT_TEXT} broke"), 'Scene cache unavailable: OSError'),
    (_escaped_entry(), 'Unsafe scene zip: entry resolves outside the extraction directory (shot/a.png)'),
], ids=['cache-unavailable', 'working-copy', 'collision', 'changed', 'os-error-strerror', 'os-error-no-strerror',
        'r2-L1-escaped-entry-names-the-zip-path'])
def test_job_errors_carry_no_local_path_and_the_log_keeps_it(caplog, exc, expected):
    """M5, r2-L1, SC-WK-5, test 20a: a fixed text, class name or zip-relative path for the manager; where a
    local path was dropped, the full text is in the WARNING."""
    caplog.set_level(logging.WARNING, logger='sethlans_worker_agent.scene_cache.acquire')

    message = error_message(exc)

    assert message == expected and ROOT_TEXT not in message and 'Unreal' not in message
    assert ROOT_TEXT not in str(exc) or str(exc) in caplog.text


@pytest.mark.parametrize('exc, expected', [
    (SceneDownloadError('HTTP 404'), 'Scene download failed: HTTP 404'),
    (InsufficientDiskError(2 * GIB, free=GIB, min_free=GIB, budget=50 * GIB),
     'Not enough disk space for the scene: it needs 2.0 GiB; the disk has 1.0 GiB free and this worker keeps '
     '1 GiB free ([scenes] MIN_FREE_GB).'),
    (ScenePathTooLongError(261, 'shot/tex/a.png'),
     'Scene path too long for Blender on Windows (261 characters, limit 259): shot/tex/a.png'),
], ids=['download', 'disk', 'path-too-long'])
def test_messages_built_from_the_payload_or_zip_keep_their_text(exc, expected):
    """SC-WK-5: these texts hold only numbers, zip-relative paths and fixed words."""
    assert error_message(exc) == expected


def test_a_linked_cache_child_gives_a_path_free_job_error(tmp_path, caplog):
    """M5, test 20a: ``w/`` replaced by a junction: the job error names no path; the WARNING names it."""
    sc = make_scene_cache(tmp_path)
    work = sc.archive.layout.w
    work.rmdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    make_link(work, outside)
    caplog.set_level(logging.WARNING)

    with pytest.raises(SceneError) as caught:
        with acquire(asset(BLEND, 'blend'), 1, Abort(), scene_cache=sc, fetch_factory=LocalFetch(BLEND)):
            pass

    assert str(caught.value) == 'Scene cache unavailable: a cache folder failed its owner or link check'
    assert str(tmp_path) not in str(caught.value)
    assert 'Scene cache child w/ is unusable' in caplog.text and str(work) in caplog.text
