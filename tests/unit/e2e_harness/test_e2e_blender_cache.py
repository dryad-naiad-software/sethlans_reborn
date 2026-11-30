# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The e2e Blender cache holds and hands out only verified builds (#388).

``tests/e2e/blender_cache.py`` keeps Blender across e2e classes: ``save``
copies the stopped manager's builds into the cache, ``prepare`` and
``seed`` give the cached builds to the next manager. A build whose bytes do
not hash to its release entry must never enter the cache or reach a
manager, no build is placed before the runner's first sweep, which would
delete it, a manager gets only the versions it wants, and versions no
manager has any more leave the cache.
"""

import hashlib
import sqlite3

import pytest

from shared.blender_sources import BuildEntry, build_file_name, current_platform_id, release_cache
from tests.e2e import blender_cache

GOOD, DAMAGED, OLD = "4.5.8", "4.4.3", "4.2.19"


@pytest.fixture
def platform_id():
    pid = current_platform_id()
    if pid is None:
        pytest.skip("this OS and architecture have no Blender build")
    return pid


def _put(root, version, platform_id, body, listed_body):
    """Write ``body`` as the build of ``version`` with a release entry for ``listed_body``."""
    name = build_file_name(version, platform_id)
    (root / version).mkdir(parents=True)
    (root / version / name).write_bytes(body)
    entry = BuildEntry(version, platform_id, name, hashlib.sha256(listed_body).hexdigest(),
                       "https://download.blender.org/release/")
    release_cache.merge(root / blender_cache.RELEASE_CACHE_NAME, version, {platform_id: entry})
    return root / version / name


def _manager_env(tmp_path, wanted=(GOOD, DAMAGED)):
    """A manager env whose database supports ``wanted`` (the table ``seed`` reads)."""
    db = tmp_path / "db.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE workers_supportedblenderversion (resolved_version TEXT)")
        conn.executemany("INSERT INTO workers_supportedblenderversion VALUES (?)", [(v,) for v in wanted])
    conn.close()
    return {"SETHLANS_MANAGER_DATA_DIR": str(tmp_path / "manager_data"), "SETHLANS_DB_NAME": str(db),
            blender_cache.FETCH_SWITCH: "1"}


def test_save_keeps_only_verified_builds_and_prunes_old_versions(tmp_path, platform_id):
    env, cache = _manager_env(tmp_path), tmp_path / "cache"
    root = blender_cache.manager_cache_root(env)
    good = _put(root, GOOD, platform_id, b"verified build", b"verified build")
    _put(root, DAMAGED, platform_id, b"half written", b"the real build")
    _put(cache, OLD, platform_id, b"an old build", b"an old build")

    blender_cache.save(env, cache)

    assert (cache / GOOD / good.name).read_bytes() == b"verified build"
    assert not list(cache.glob(f"{DAMAGED}/*"))  # neither the build nor a .part
    assert not (cache / OLD).exists()


def test_seed_hands_over_wanted_verified_builds_and_drops_damaged_ones(tmp_path, platform_id):
    env, cache = _manager_env(tmp_path), tmp_path / "cache"
    good = _put(cache, GOOD, platform_id, b"verified build", b"verified build")
    damaged = _put(cache, DAMAGED, platform_id, b"bit rot", b"the real build")
    _put(cache, OLD, platform_id, b"not wanted", b"not wanted")
    blender_cache.prepare(env, cache)
    root = blender_cache.manager_cache_root(env)
    (root / blender_cache.SWEEP_MARKER).rmdir()  # what the runner's first sweep does

    assert blender_cache.seed(env, cache) is True

    assert blender_cache.FETCH_SWITCH not in env  # the manager's runner checks and serves it
    assert (root / GOOD / good.name).read_bytes() == b"verified build"
    assert release_cache.lookup(root / blender_cache.RELEASE_CACHE_NAME, GOOD, platform_id) is not None
    assert not (root / DAMAGED).exists()
    assert not damaged.exists()
    assert not (root / OLD).exists()


def test_seed_places_nothing_before_the_runners_first_sweep(tmp_path, platform_id):
    env, cache = _manager_env(tmp_path), tmp_path / "cache"
    good = _put(cache, GOOD, platform_id, b"verified build", b"verified build")
    blender_cache.prepare(env, cache)

    with pytest.raises(AssertionError, match="did not sweep"):
        blender_cache.seed(env, cache, timeout=0)

    assert not (blender_cache.manager_cache_root(env) / GOOD / good.name).exists()
