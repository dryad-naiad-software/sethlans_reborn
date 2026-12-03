# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Acquire and the check before each job (Blender scenes SC-WK-3, D3; tests 14 and 14a).

Real files under ``tmp_path``; the manager's download is the counting ``LocalFetch``.
"""
import os
import threading

import pytest

from sethlans_worker_agent.project_archive import integrity, populate
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.entry_record import read_record, record_digest
from sethlans_worker_agent.project_archive.errors import AbortedError
from sethlans_worker_agent.project_archive.fs_unlink import is_read_only
from sethlans_worker_agent.scene_cache import check
from sethlans_worker_agent.scene_cache.acquire import acquire
from sethlans_worker_agent.scene_cache.root import SceneCache

from ._world import BLEND, ZIP_BLEND, ZIP_FILES, LocalFetch, asset, make_scene_cache, rewrite_keeping_stat, zip_bytes

NEVER = Abort()
SCENES = {
    'blend': (BLEND, 'scene.blend', {'scene.blend': BLEND}),
    'zip': (zip_bytes(), ZIP_BLEND, ZIP_FILES),
}


def _job(scene_cache, data, kind, blend_path, fetch, job_id=1, abort=NEVER, body=None):
    payload = asset(data, kind, blend_path if kind == 'zip' else '')
    with acquire(payload, job_id, abort, scene_cache=scene_cache, fetch_factory=fetch) as scene:
        if body is not None:
            body(scene)
        return scene


@pytest.mark.parametrize('kind', ['blend', 'zip'])
def test_miss_downloads_once_links_and_copies_cache_files(tmp_path, kind):
    """SC-WK-3, Blender m4: one GET, read-only entry, linked files, copied writable Blender caches and
    ``*.oso`` files, the right .blend."""
    data, blend_rel, files = SCENES[kind]
    sc, fetch, seen = make_scene_cache(tmp_path), LocalFetch(data), {}

    def inspect(scene):
        root = scene.work_root
        assert scene.blend_path == str(root.joinpath(*blend_rel.split('/')))
        for rel, content in files.items():
            work, cached = root.joinpath(*rel.split('/')), sc.archive.entry_dir(scene.sha256) / 'tree' / rel
            assert work.read_bytes() == content and is_read_only(os.stat(cached))
            copied = 'blendcache_' in rel or 'cache_fluid' in rel or rel.endswith(('.bphys', '.oso'))
            assert os.path.samefile(work, cached) is not copied
            assert is_read_only(os.stat(work)) is not copied
        seen['root'] = root

    _job(sc, data, kind, blend_rel, fetch, body=inspect)

    assert fetch.gets == 1 and not seen['root'].exists()  # the work copy is gone after the scope
    _job(sc, data, kind, blend_rel, fetch)
    assert fetch.gets == 1  # a hit makes no request


def test_single_file_publish_holds_the_populate_reservation(tmp_path, monkeypatch):
    """SC-WK-3 step 4: CACHE_MAX counts the .blend through its publish."""
    sc, held = make_scene_cache(tmp_path), []
    real = populate.publish

    def spy(cache, tmp_dir, record, **kwargs):
        held.append(cache.ledger.in_flight_populate)
        return real(cache, tmp_dir, record, **kwargs)
    monkeypatch.setattr(populate, 'publish', spy)

    _job(sc, BLEND, 'blend', '', LocalFetch(BLEND))

    assert held == [len(BLEND)] and sc.archive.ledger.in_flight_populate == 0


def _count_hashes(monkeypatch):
    counter = []
    real_blend, real_zip = check.sha256_file, integrity._sha256
    monkeypatch.setattr(check, 'sha256_file', lambda path, abort: counter.append(path) or real_blend(path, abort))
    monkeypatch.setattr(integrity, '_sha256', lambda path, abort: counter.append(path) or real_zip(path, abort))
    return counter


@pytest.mark.parametrize('kind, expected', [('blend', 3), ('zip', len(ZIP_FILES))])
def test_hits_after_a_start_hash_as_d3_says(tmp_path, monkeypatch, kind, expected):
    """D3: a .blend is hashed against the pin on every job; a zip once after a (simulated) worker start."""
    data, blend_rel, _files = SCENES[kind]
    first, fetch = make_scene_cache(tmp_path), LocalFetch(data)
    _job(first, data, kind, blend_rel, fetch)
    counter = _count_hashes(monkeypatch)
    _job(first, data, kind, blend_rel, fetch)
    assert len(counter) == (1 if kind == 'blend' else 0)  # this process downloaded it: no zip re-hash
    counter.clear()
    restarted = SceneCache(archive=first.archive, stall_seconds=5.0)  # a new process's empty rehashed set
    for _ in range(3):
        _job(restarted, data, kind, blend_rel, fetch)
    assert len(counter) == expected and fetch.gets == 1


def test_blend_record_rewritten_to_match_is_still_caught_by_the_pin(tmp_path):
    """D3: the .blend hash is compared with the pin itself, not the record's copy of it."""
    sc, fetch = make_scene_cache(tmp_path), LocalFetch(BLEND)
    pin = _job(sc, BLEND, 'blend', '', fetch).sha256
    entry = sc.archive.entry_dir(pin)
    rewrite_keeping_stat(entry / 'tree' / 'scene.blend', b'X')
    with sc.archive.lock:  # a forger who also rewrote the record and the anchor (e.g. across a restart)
        sc.archive.entry_locked(pin).record_digest = record_digest(read_record(entry))

    _job(sc, BLEND, 'blend', '', fetch)

    assert fetch.gets == 2  # quarantined, downloaded again
    assert (entry / 'tree' / 'scene.blend').read_bytes() == BLEND


def test_zip_changed_with_time_reset_is_caught_after_a_start(tmp_path):
    """D3, AC-6a: a mismatch at the first job after a start quarantines the entry and fetches it again."""
    data = SCENES['zip'][0]
    sc, fetch = make_scene_cache(tmp_path), LocalFetch(data)
    pin = _job(sc, data, 'zip', ZIP_BLEND, fetch).sha256
    rewrite_keeping_stat(sc.archive.entry_dir(pin) / 'tree' / 'shot' / 'tex' / 'red.png', b'Q')

    _job(sc, data, 'zip', ZIP_BLEND, fetch)
    assert fetch.gets == 1  # the accepted limit within one run
    _job(SceneCache(archive=sc.archive, stall_seconds=5.0), data, 'zip', ZIP_BLEND, fetch)
    assert fetch.gets == 2


@pytest.mark.parametrize('kind', ['blend', 'zip'])
def test_abort_during_the_hash_releases_and_keeps_the_entry(tmp_path, kind):
    """SC-WK-3 step 2: an abort during the hash takes the stop path; the entry stays ready."""
    data, blend_rel, _files = SCENES[kind]
    sc, fetch = make_scene_cache(tmp_path), LocalFetch(data)
    pin = _job(sc, data, kind, blend_rel, fetch).sha256
    stop = threading.Event()
    stop.set()
    restarted = SceneCache(archive=sc.archive, stall_seconds=5.0)

    with pytest.raises(AbortedError):
        _job(restarted, data, kind, blend_rel, fetch, abort=Abort(shutdown=stop))

    assert sc.archive.refcount(pin) == 0 and sc.archive.state(pin) == 'ready'
