# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The process's scene cache (Blender scenes SC-WK-1, SC-WK-2, SC-WK-8, SC-WK-10; tests 20 and 21).

An unusable cache takes Blender out of the poll until the retry opens it; the start-up clean runs only
under the root's owner lock and never follows a link; importing ``scene_cache`` loads no Unreal code.
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from sethlans_worker_agent import job_processor, system_monitor
from sethlans_worker_agent.project_archive import owner_lock
from sethlans_worker_agent.project_archive.cache import CacheLimits
from sethlans_worker_agent.scene_cache import root as scene_root, runtime
from tests.unit.shared._data_folder_helpers import make_link

GIB = 1024 ** 3
REPO = Path(__file__).resolve().parents[4]


def _settings(tmp_path, root=None, unreal=''):
    data = tmp_path / 'data'
    return scene_root.StartSettings(root=root or data / 'scenes', unreal_dir=unreal, assets_dir=data / 'assets',
                                    temp_dir=data / 'temp', limits=CacheLimits(100 * GIB, GIB, 0), stall_seconds=5.0)


def _poll_versions(mocker):
    mocker.patch('sethlans_worker_agent.job_processor.tool_manager_instance.scan_for_local_blenders',
                 return_value=[{'version': '4.5.0'}])
    mocker.patch.object(system_monitor, '_answered_blenders', frozenset({'4.5.0'}))
    mocker.patch.object(system_monitor, '_versions_ready', True)  # a required version is installed (#776)
    return job_processor._build_poll_params(['CPU']).get('available_versions')


def test_unusable_cache_drops_blender_from_the_poll_until_the_retry_opens_it(tmp_path, mocker):
    """SC-WK-2, AC-8: no available_versions while unusable; the retry brings them back; SC-WK-8 waits for the lock."""
    settings = _settings(tmp_path)
    settings.root.mkdir(parents=True)
    (settings.assets_dir / 'old').mkdir(parents=True)
    other = owner_lock.OwnerLock(settings.root)  # another worker process holds the scene folder
    assert other.try_acquire()
    stop = threading.Event()
    stop.set()  # the retry thread ends at once; the test runs its step itself

    assert runtime.startup(settings, stop_event=stop) is False

    assert runtime.reason() == owner_lock.OWNER_LOCK_REASON and runtime.blender_jobs_allowed() is False
    assert _poll_versions(mocker) is None
    assert settings.assets_dir.exists()  # nothing is cleaned without the lock
    assert runtime._thread is not None and runtime._thread.daemon
    other.release()
    assert runtime.retry_now() is True
    assert runtime.blender_jobs_allowed() is True and _poll_versions(mocker) == '4.5.0'
    assert not settings.assets_dir.exists() and runtime.current().archive.layout.root == settings.root


def test_startup_clean_never_follows_a_link(tmp_path):
    """SC-WK-8: the old assets/ link and a link in temp/ go as links; their targets stay."""
    settings = _settings(tmp_path)
    outside = tmp_path / 'outside'
    (outside / 'kept').mkdir(parents=True)
    (outside / 'kept' / 'file.txt').write_text('keep')
    settings.assets_dir.parent.mkdir(parents=True)
    make_link(settings.assets_dir, outside)
    settings.temp_dir.mkdir()
    (settings.temp_dir / 'tmp1234.py').write_text('import bpy')
    make_link(settings.temp_dir / 'linked', outside / 'kept')

    assert runtime.startup(settings) is True

    assert not os.path.lexists(settings.assets_dir) and list(settings.temp_dir.iterdir()) == []
    assert (outside / 'kept' / 'file.txt').read_text() == 'keep'


@pytest.mark.parametrize('layout', ['scenes-inside-unreal', 'unreal-inside-scenes', 'same'])
def test_root_and_unreal_cache_must_not_contain_each_other(tmp_path, layout):
    unreal = tmp_path / 'unreal'
    root = {'scenes-inside-unreal': unreal / 'scenes', 'unreal-inside-scenes': tmp_path,
            'same': unreal}[layout]

    assert runtime.startup(_settings(tmp_path, root=root, unreal=str(unreal)), stop_event=threading.Event()) is False

    assert runtime.reason() == scene_root.NESTED_REASON


def test_importing_scene_cache_loads_no_unreal_code():
    """SC-WK-10: a fresh interpreter keeps unreal_executor, unreal_share and the share pipeline out."""
    code = ("import json, sys; import sethlans_worker_agent.scene_cache; "
            "print(json.dumps(sorted(m for m in sys.modules if m.startswith('sethlans_worker_agent.'))))")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(REPO / 'worker'), str(REPO)]))
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60, env=env,
                         cwd=str(REPO), check=True).stdout
    loaded = json.loads(out.strip().splitlines()[-1])
    banned = ('unreal_executor', 'unreal_share', 'share_copy', 'reachability', 'overlay', 'workspace')
    assert [m for m in loaded if any(part in m.split('.') for part in banned)] == []


def test_r2_4_the_gate_stays_closed_while_the_cache_opens(tmp_path, monkeypatch):
    """R2-4, C23-5: during the open (recovery, reconcile walk) no Blender job is polled; a good open opens it."""
    seen, real_open = [], scene_root.open_scene_cache

    def spying_open(settings, **kwargs):
        seen.append(runtime.blender_jobs_allowed())
        return real_open(settings, **kwargs)
    monkeypatch.setattr(scene_root, 'open_scene_cache', spying_open)

    assert runtime.startup(_settings(tmp_path)) is True

    assert seen == [False] and runtime.blender_jobs_allowed() is True


def test_r2_4_a_failed_open_after_recovery_leaves_the_volume(tmp_path, monkeypatch):
    """R2-4: when the open fails after ``recover`` registered the cache, the cache unregisters (``close``)."""
    from sethlans_worker_agent.project_archive import volume_ledger
    settings = _settings(tmp_path)

    def probe_fails(*_args):
        raise OSError('probe failed')
    monkeypatch.setattr(scene_root.fs_unlink, 'link_delete_works', probe_fails)

    assert runtime.startup(settings, stop_event=threading.Event()) is False

    assert runtime.blender_jobs_allowed() is False
    assert volume_ledger.for_root(settings.root).others(None) == []
