# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every Unreal slot uses one folder of finished shader files (#809)."""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import startup_recovery, zen_private
from tests._unreal_system import LINUX, pin_system


@pytest.fixture
def cache(tmp_path, monkeypatch):
    root = tmp_path / 'uecache'
    (root / 'trash').mkdir(parents=True)
    monkeypatch.setattr(startup_recovery, 'user_state', SimpleNamespace(
        profile_dir=lambda c, n=0: str(root / f'ueprofile-{n}'), repair_profile=lambda *a: None,
        housekeeping=lambda p: None))
    monkeypatch.setattr(startup_recovery, 'isolation_state', SimpleNamespace(register=lambda p: None))
    return root


def fill(folder):
    folder.mkdir(parents=True)
    (folder / 'entry').write_bytes(b'shader')
    return folder / 'entry'


def test_linux_slots_name_the_same_folder_and_their_own_zen(monkeypatch):
    """#809: the rule is the same on Linux, with its own path separators."""
    pin_system(monkeypatch, LINUX)
    flags = [zen_private.zen_flags('/srv/uecache', 8668 + n, n) for n in (0, 1)]
    assert [f[1] for f in flags] == ['-LocalDataCachePath=/srv/uecache/zen/fs'] * 2
    assert [f[0] for f in flags] == ['-ZenDataPath=/srv/uecache/zen/data', '-ZenDataPath=/srv/uecache/zen-s1/data']


def test_preparing_a_slot_keeps_what_another_one_finished(cache):
    """#809: a slot that starts while another one renders empties nothing."""
    entry = fill(cache / 'zen' / 'fs')
    zen_private.ensure_zen_dirs(cache, 1)
    assert entry.read_bytes() == b'shader' and (cache / 'zen-s1' / 'data').is_dir()


def test_removing_the_zen_folder_of_one_slot_leaves_the_shared_files(cache):
    """#809: a slot's own folder holds nothing another slot needs, and comes back at its next launch."""
    zen_private.ensure_zen_dirs(cache, 1)
    entry = cache / 'zen' / 'fs' / 'entry'
    entry.write_bytes(b'shader')
    assert startup_recovery.fs_safe.remove_tree(cache / 'zen-s1')
    zen_private.ensure_zen_dirs(cache, 1)
    assert entry.exists() and list((cache / 'zen-s1').iterdir()) == [cache / 'zen-s1' / 'data']


def test_the_start_removes_the_file_caches_no_slot_uses_any_more(cache):
    """#809: the old folders are freed at once, with neither a Zen nor the shared files touched."""
    old = [fill(cache / f'zen-s{n}' / 'fs').parent for n in (1, 15)]
    kept = [fill(cache / 'zen' / 'fs'), fill(cache / 'zen-s1' / 'data')]
    startup_recovery._step_1b(cache)
    assert not any(folder.exists() for folder in old) and list((cache / 'trash').iterdir()) == []
    assert all(entry.exists() for entry in kept)


def test_an_old_file_cache_that_stays_does_not_stop_the_start(cache, monkeypatch, caplog):
    """#809: a file somebody holds open costs space only."""
    entry = fill(cache / 'zen-s1' / 'fs')
    monkeypatch.setattr(startup_recovery.fs_safe, 'move_aside', lambda path, trash: None)
    startup_recovery._step_1b(cache)
    assert entry.exists() and 'could not be removed completely' in caplog.text


def test_nothing_is_removed_below_a_link(cache, tmp_path):
    """#809: a slot folder that is a link leads to files that are not the farm's."""
    entry = fill(tmp_path / 'elsewhere' / 'fs')
    try:
        (cache / 'zen-s1').symlink_to(tmp_path / 'elsewhere', target_is_directory=True)
    except OSError:
        pytest.skip('this account may not make links')
    startup_recovery._step_1b(cache)
    assert entry.exists()
