# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A job wanting an entry while another thread deletes it (concurrency review R2-1, Unreal review UC3-6;
Blender scenes SC-WK-6).

The key is held in ``cache.removing`` only for the rename into ``trash/``. Once ``p/<key16>`` is
free, a job caches the same archive again at once, beside the trashed tree that is still being
deleted; the late end of the old removal never drops the key of a newer removal.
"""
import threading

from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.layout import key16
from sethlans_worker_agent.scene_cache.acquire import acquire

from ._world import BLEND, LocalFetch, asset, make_scene_cache, sha256

PIN = sha256(BLEND)
WAIT = 10


def _dispose_in_thread(sc, moved, release):
    """Start disposing the idle entry on a second thread; its delete waits for ``release``."""
    archive = sc.archive
    real_delete = archive.trash.delete

    def slow_delete(path, size):
        moved.set()  # renamed into trash/, the delete is about to start
        assert release.wait(WAIT)
        real_delete(path, size)
    archive.trash.delete = slow_delete
    with archive.lock:
        removals = archive.begin_eviction_locked([archive.entry_locked(PIN)])
    thread = threading.Thread(target=archive.dispose, args=(removals,), name='dispose-x', daemon=True)
    thread.start()
    return thread, real_delete


def test_r2_1_uc3_6_a_job_caches_the_entry_again_during_its_slow_delete(tmp_path):
    """R2-1/UC3-6: after the move-aside, the job misses, downloads and publishes normally (no collision);
    the old removal's end leaves a newer removal's key in ``removing``."""
    sc, fetch = make_scene_cache(tmp_path), LocalFetch(BLEND)
    with acquire(asset(BLEND, 'blend'), 1, Abort(), scene_cache=sc, fetch_factory=fetch):
        pass
    moved, release = threading.Event(), threading.Event()
    thread, real_delete = _dispose_in_thread(sc, moved, release)
    try:
        assert moved.wait(WAIT)
        assert key16(PIN) not in sc.archive.removing

        with acquire(asset(BLEND, 'blend'), 2, Abort(), scene_cache=sc, fetch_factory=fetch) as scene:
            assert scene.sha256 == PIN and fetch.gets == 2
        assert sc.archive.state(PIN) == 'ready'

        with sc.archive.lock:  # a newer removal of the re-published entry starts
            newer = sc.archive.begin_eviction_locked([sc.archive.entry_locked(PIN)])
    finally:
        release.set()
        thread.join(WAIT)
    assert not thread.is_alive() and key16(PIN) in sc.archive.removing  # never dropped by the old removal
    sc.archive.trash.delete = real_delete
    sc.archive.dispose(newer)
    assert key16(PIN) not in sc.archive.removing and list(sc.archive.layout.trash.iterdir()) == []
