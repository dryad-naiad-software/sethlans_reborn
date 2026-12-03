# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One owner lock per folder (Blender scenes SC-WK-1; test 17) and one ledger per volume (SC-WK-6;
test 18).
"""
import threading

import pytest

from sethlans_worker_agent.project_archive import eviction, owner_lock, volume_ledger
from sethlans_worker_agent.project_archive.errors import InsufficientDiskError
from sethlans_worker_agent.project_archive.volume_ledger import VolumeLedger

from ._world import make_scene_cache


def test_scene_lock_is_its_own_beside_the_unreal_lock(tmp_path):
    """SC-WK-1: the Unreal cache's lock held, the scene folder's lock is taken and held separately."""
    unreal, scenes = tmp_path / 'unreal', tmp_path / 'scenes'
    unreal.mkdir()
    scenes.mkdir()
    assert owner_lock.acquire_for_process(unreal) is True
    assert owner_lock.held_for_process(scenes) is False
    assert owner_lock.acquire_for_process(scenes) is True
    assert owner_lock.held_for_process(scenes) is True and owner_lock.held_for_process(unreal) is True
    assert owner_lock.OwnerLock(scenes).try_acquire() is False  # a second lock on the same folder fails
    owner_lock.release_for_process(scenes)
    assert owner_lock.held_for_process(unreal) is True and owner_lock.held_for_process(scenes) is False


@pytest.mark.parametrize('second', ['inside', 'outside'])
def test_nested_folders_are_refused(tmp_path, second):
    outer = tmp_path / 'data'
    inner = outer / 'scenes'
    inner.mkdir(parents=True)
    first, other = (outer, inner) if second == 'inside' else (inner, outer)
    assert owner_lock.acquire_for_process(first) is True
    assert owner_lock.acquire_for_process(other) is False and owner_lock.held_for_process(other) is False


def test_two_caches_on_one_volume_cannot_reserve_the_same_free_bytes(tmp_path):
    """SC-WK-6: free 100, MIN_FREE 50: 40 bytes for one cache leave only 10 for the other."""
    volume = VolumeLedger()
    gib = 1024 ** 3
    unreal = make_scene_cache(tmp_path, name='unreal', free=100 * gib, min_free=50 * gib, volume=volume)
    scenes = make_scene_cache(tmp_path, name='scenes', free=100 * gib, min_free=50 * gib, volume=volume)

    held = eviction.reserve(unreal.archive, 40 * gib)
    with pytest.raises(InsufficientDiskError):
        eviction.reserve(scenes.archive, 20 * gib)
    with eviction.reserve(scenes.archive, 10 * gib):
        assert volume.in_flight_reserved == 50 * gib
    held.release()
    assert volume.in_flight_reserved == 0


def test_for_root_gives_one_ledger_per_volume(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'b').mkdir()
    assert volume_ledger.for_root(tmp_path / 'a') is volume_ledger.for_root(tmp_path / 'b')


class _OrderedLock:
    """A lock that records, on every acquire, whether the volume lock was already held."""

    def __init__(self, name, log, volume=None):
        self._lock, self._name, self._log, self._volume = threading.Lock(), name, log, volume

    def acquire(self, *args, **kwargs):
        if self._volume is not None:
            self._log.append((self._name, self._volume.locked()))
        return self._lock.acquire(*args, **kwargs)

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()

    __enter__ = acquire

    def __exit__(self, *exc):
        self.release()


def test_lock_order_cache_lock_never_taken_under_the_volume_lock(tmp_path):
    """SC-WK-6: the index lock first, then the volume lock (a leaf)."""
    sc, log = make_scene_cache(tmp_path), []
    volume = sc.archive.ledger.volume
    volume.lock = _OrderedLock('volume', log)
    sc.archive.lock = _OrderedLock('cache', log, volume.lock)

    with eviction.reserve(sc.archive, 1024) as reservation:
        reservation.consume(512)
    sc.archive.ledger.volume.add_pending(10)

    assert log and all(not volume_held for _name, volume_held in log)
