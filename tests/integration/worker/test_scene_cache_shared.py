# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene cache against a real HTTPS "manager" on loopback (Blender scenes SC-WK-3, SC-WK-4, D3;
tests 23 and 24).

The real download (``fetch.make_fetch``) runs on its own pinned session; the cache, the read-only
entries, the hard-linked work copies and the ignore-read-only delete are real files under ``tmp_path``.
"""
import os
import sys
import threading

import pytest

from sethlans_worker_agent import config, tls_adapter
from sethlans_worker_agent.project_archive import fs_unlink
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.scene_cache import fetch
from sethlans_worker_agent.scene_cache.acquire import acquire
from sethlans_worker_agent.scene_cache.root import SceneCache
from tests.integration.worker._scene_server import serving
from tests.unit.worker.scene_cache._world import (
    BLEND, ZIP_BLEND, asset, make_scene_cache, rewrite_keeping_stat, sha256, zip_bytes,
)

SCENE_PATH = '/api/assets/7/scene/'
ZIP = zip_bytes()
POSIX_ROOT = sys.platform != 'win32' and os.geteuid() == 0  # root ignores a read-only mode


@pytest.fixture
def manager(tmp_path, monkeypatch):
    def start(data):
        context = serving(tmp_path, {SCENE_PATH: data})
        server = context.__enter__()
        monkeypatch.setattr(config, 'MANAGER_API_URL', server.url + 'api/')
        started.append(context)
        return server
    started = []
    yield start
    for context in started:
        context.__exit__(None, None, None)


def _fetcher(server):
    return lambda sc, payload: fetch.make_fetch(sc, payload, poll_seconds=0.02,
                                                session_factory=lambda: tls_adapter._new_session(server.fingerprint))


def _job(sc, server, data, kind, body=None, job_id=1):
    payload = asset(data, kind, ZIP_BLEND if kind == 'zip' else '')
    with acquire(payload, job_id, Abort(), scene_cache=sc, fetch_factory=_fetcher(server)) as scene:
        if body is not None:
            body(scene)
        return scene


def test_two_jobs_share_one_download_and_get_their_own_work_copies(tmp_path, manager):
    server, sc = manager(ZIP), make_scene_cache(tmp_path)
    both, roots, errors = threading.Barrier(2, timeout=20), [], []

    def job(job_id):
        try:
            _job(sc, server, ZIP, 'zip', job_id=job_id, body=lambda scene: (roots.append(scene.work_root), both.wait()))
        except Exception as exc:  # noqa: BLE001 - reported below
            errors.append(exc)
    threads = [threading.Thread(target=job, args=(n,)) for n in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert errors == [] and server.gets == [SCENE_PATH]
    assert len(set(roots)) == 2 and not any(root.exists() for root in roots)


@pytest.mark.skipif(POSIX_ROOT, reason='root ignores a read-only file mode')
def test_a_linked_file_cannot_be_opened_for_writing(tmp_path, manager):
    server, sc = manager(BLEND), make_scene_cache(tmp_path)

    def write_through_link(scene):
        with pytest.raises(PermissionError):
            open(scene.blend_path, 'r+b')
    pin = _job(sc, server, BLEND, 'blend', body=write_through_link).sha256

    cached = sc.archive.entry_dir(pin) / 'tree' / 'scene.blend'
    assert sha256(cached.read_bytes()) == pin and sc.archive.state(pin) == 'ready'


def test_a_changed_blend_is_downloaded_again_before_the_next_job(tmp_path, manager):
    """D3, AC-6: a byte changed with its time reset is caught by the next job's hash against the pin."""
    server, sc = manager(BLEND), make_scene_cache(tmp_path)
    pin = _job(sc, server, BLEND, 'blend').sha256
    rewrite_keeping_stat(sc.archive.entry_dir(pin) / 'tree' / 'scene.blend', b'Z')

    _job(sc, server, BLEND, 'blend')

    assert server.gets == [SCENE_PATH, SCENE_PATH]


def test_a_changed_zip_is_caught_at_the_first_job_after_a_start(tmp_path, manager):
    """D3, AC-6a: within one run the stat walk cannot see it (the accepted limit); after a start it is caught."""
    server, sc = manager(ZIP), make_scene_cache(tmp_path)
    pin = _job(sc, server, ZIP, 'zip').sha256
    rewrite_keeping_stat(sc.archive.entry_dir(pin) / 'tree' / 'shot' / 'tex' / 'red.png', b'Z')

    _job(sc, server, ZIP, 'zip')
    assert server.gets == [SCENE_PATH]
    _job(SceneCache(archive=sc.archive, stall_seconds=5.0), server, ZIP, 'zip')
    assert server.gets == [SCENE_PATH, SCENE_PATH]


def test_ignore_read_only_delete_of_a_hard_link_keeps_the_other_link_read_only(tmp_path):
    """SC-WK-4 step 2 (test 24); skipped where the file system cannot do it."""
    if not fs_unlink.link_delete_works(tmp_path):
        pytest.skip('the ignore-read-only delete of a hard link is not supported here')
    original, link = tmp_path / 'cached.blend', tmp_path / 'work.blend'
    original.write_bytes(BLEND)
    os.chmod(original, 0o400)
    os.link(original, link)

    fs_unlink.unlink_ignore_readonly(link)

    st = os.stat(original)
    assert not os.path.lexists(link) and fs_unlink.is_read_only(st) and st.st_nlink == 1
    assert original.read_bytes() == BLEND
    os.chmod(original, 0o600)
