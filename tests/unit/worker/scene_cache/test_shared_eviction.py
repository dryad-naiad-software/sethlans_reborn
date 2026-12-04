# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared eviction between the Unreal cache and the scene cache on one volume (Blender scenes SC-WK-6,
D11; test 18; Unreal review UC3-1 and UC3-4).

Two real ``ArchiveCache`` objects share one ``VolumeLedger``. Entries are real ``p/<key16>/``
folders with recorded sizes; the fake disk's ``free`` grows by an entry's recorded size once its
folder is gone, as a real disk would.
"""
import threading
from collections import namedtuple

import pytest

from sethlans_worker_agent.project_archive import eviction, owner_lock
from sethlans_worker_agent.project_archive.cache import QUARANTINED, ArchiveCache, CacheLimits, Entry
from sethlans_worker_agent.project_archive.errors import InsufficientDiskError
from sethlans_worker_agent.project_archive.layout import CacheLayout
from sethlans_worker_agent.project_archive.volume_ledger import VolumeLedger
from shared import owner_only_acl

DiskUsage = namedtuple('DiskUsage', 'total used free')
MIN_FREE = 1000
CAP = 10 ** 9


class Disk:
    """``free`` = base + recorded sizes of entries whose folders were deleted."""

    def __init__(self, base):
        self.base, self.entries = base, []  # (entry_dir, size)

    def __call__(self, _path):
        freed = sum(size for path, size in self.entries if not path.exists())
        return DiskUsage(10 ** 12, 0, self.base + freed)


def _sha(tag: str) -> str:
    return (tag * 64)[:64]


def _cache(tmp_path, name, volume, disk):
    root = tmp_path / name
    owner_only_acl.create_owner_only_dir(root)
    assert owner_lock.acquire_for_process(root)
    layout = CacheLayout(root, name=f'{name} cache')
    layout.ensure_children()
    cache = ArchiveCache(layout, CacheLimits(CAP, MIN_FREE), disk_usage=disk, volume=volume, name=f'{name} cache')
    volume.register(cache)
    return cache


def _fill(cache, disk, entries):
    """``entries``: (tag, size, last_used[, refcount, state]); each gets a real entry folder."""
    rows = []
    for tag, size, last_used, *rest in entries:
        sha = _sha(tag)
        folder = cache.entry_dir(sha)
        (folder / 'tree').mkdir(parents=True)
        (folder / 'tree' / 'f.bin').write_bytes(b'x')
        disk.entries.append((folder, size))
        refcount, state = list(rest) + [0, 'ready'][len(rest):]
        rows.append(Entry(sha, size, float(last_used), 'x', record_digest='d', state=state, refcount=refcount))
    cache.load(rows)


@pytest.fixture
def pair(tmp_path):
    disk = Disk(MIN_FREE)
    volume = VolumeLedger()
    return _cache(tmp_path, 'Unreal', volume, disk), _cache(tmp_path, 'Scene', volume, disk), disk


@pytest.mark.parametrize('direction', ['unreal-asks-scenes', 'scenes-asks-unreal'])
def test_a_reservation_frees_the_other_caches_idle_entries_oldest_first(pair, direction):
    """UC3-1, D11, test 18: own idle entries first, then the other cache's, oldest first, no more than needed."""
    unreal, scenes, disk = pair
    asking, other = (unreal, scenes) if direction == 'unreal-asks-scenes' else (scenes, unreal)
    _fill(asking, disk, [('a', 10, 5)])
    _fill(other, disk, [('1', 10, 1), ('2', 10, 2), ('3', 10, 3)])

    reservation = eviction.reserve(asking, 25)

    assert reservation.amount == 25
    assert asking.state(_sha('a')) is None
    assert [other.state(_sha(tag)) for tag in '123'] == [None, None, 'ready']
    assert other.entry_dir(_sha('3')).exists() and not other.entry_dir(_sha('1')).exists()
    reservation.release()


def test_entries_in_use_being_filled_or_quarantined_and_held_are_never_evicted(pair):
    """UC3-1, test 18: refcount > 0, a held populate lock and a held quarantined entry all stay."""
    unreal, scenes, disk = pair
    _fill(scenes, disk, [('u', 10, 1, 1), ('q', 10, 2, 1, QUARANTINED), ('p', 10, 3), ('i', 10, 4)])

    with scenes.populate_locks.hold(_sha('p')):
        reservation = eviction.reserve(unreal, 10)

    assert scenes.state(_sha('i')) is None
    assert scenes.refcount(_sha('u')) == 1 and scenes.state(_sha('q')) == QUARANTINED
    assert scenes.state(_sha('p')) == 'ready'
    reservation.release()


def test_not_enough_idle_bytes_anywhere_evicts_nothing_and_keeps_the_unreal_error(pair):
    """UC3-1, test 18: when even every idle entry is not enough, nothing goes and the error is unchanged."""
    unreal, scenes, disk = pair
    _fill(unreal, disk, [('a', 10, 1)])
    _fill(scenes, disk, [('1', 10, 1)])

    with pytest.raises(InsufficientDiskError, match=r'^Insufficient local disk for Unreal project cache: it needs '):
        eviction.reserve(unreal, 50)

    assert unreal.state(_sha('a')) == 'ready' and scenes.state(_sha('1')) == 'ready'


def test_a_closed_cache_is_never_asked(pair):
    """UC3-1: a cache that left the volume (``close``) keeps its entries."""
    unreal, scenes, disk = pair
    _fill(scenes, disk, [('1', 10, 1)])
    scenes.close()

    with pytest.raises(InsufficientDiskError):
        eviction.reserve(unreal, 10)

    assert scenes.state(_sha('1')) == 'ready' and unreal.ledger.volume.others(unreal) == []


class _Tracked:
    """A cache index lock that fails the test when a thread takes a second cache lock, or the volume lock is held."""

    held = threading.local()

    def __init__(self, volume_lock, errors):
        self._lock, self._volume_lock, self._errors = threading.Lock(), volume_lock, errors

    def __enter__(self):
        if getattr(self.held, 'count', 0) or self._volume_lock.locked():
            self._errors.append('two cache locks, or a cache lock under the volume lock')
        self._lock.acquire()
        self.held.count = getattr(self.held, 'count', 0) + 1
        return self

    def __exit__(self, *exc):
        self.held.count -= 1
        self._lock.release()


def test_no_thread_ever_holds_two_cache_locks(pair):
    """D11, test 18: shared eviction works on one cache lock at a time, the volume lock nested inside."""
    unreal, scenes, disk = pair
    errors = []
    for cache in (unreal, scenes):
        cache.lock = _Tracked(cache.ledger.volume.lock, errors)
    _fill(unreal, disk, [('a', 10, 1)])
    _fill(scenes, disk, [('1', 10, 1), ('2', 10, 2)])

    eviction.reserve(unreal, 25).release()

    assert errors == [] and scenes.state(_sha('1')) is None


def test_free_read_check_and_victim_choice_share_one_volume_lock_hold(pair, monkeypatch):
    """UC3-4: the free-space read and the victim choice both run while the volume lock is held."""
    unreal, scenes, disk = pair
    _fill(unreal, disk, [('a', 10, 1), ('b', 10, 2)])
    volume, seen = unreal.ledger.volume, []
    real_disk, real_candidates = unreal._disk_usage, unreal.lru_candidates_locked
    monkeypatch.setattr(unreal, '_disk_usage', lambda path: seen.append(('read', volume.lock.locked()))
                        or real_disk(path))
    monkeypatch.setattr(unreal, 'lru_candidates_locked', lambda: seen.append(('choose', volume.lock.locked()))
                        or real_candidates())

    eviction.reserve(unreal, 10).release()

    assert seen[:2] == [('read', True), ('choose', True)]
    assert unreal.state(_sha('a')) is None and unreal.state(_sha('b')) == 'ready'
