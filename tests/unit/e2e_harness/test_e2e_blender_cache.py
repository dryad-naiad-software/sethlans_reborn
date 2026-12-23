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
manager has any more leave the cache. A wanted build the cache lacks is
left to the manager; an unreachable release list ends the session at once,
and the worker's install failure line stays the one the harness looks for
(#227).
"""

import hashlib
import sqlite3

import pytest

from sethlans_worker_agent import blender_install, blender_staging
from sethlans_worker_agent.blender_from_manager import ManagerAnswer, ManagerResult
from shared.blender_sources import (
    AllSourcesFailedError, BuildEntry, build_file_name, current_platform_id, release_cache,
)
from tests.e2e import benchmark_seed, blender_cache

GOOD, DAMAGED, OLD = "4.5.8", "4.4.3", "4.2.19"


@pytest.fixture
def platform_id():
    pid = current_platform_id()
    if pid is None:
        pytest.skip("this OS and architecture have no Blender build")
    return pid


@pytest.fixture(autouse=True)
def lookups(monkeypatch):
    """No network: the release list answers; returns the ``(version, cache_file)`` of each lookup."""
    asked = []
    monkeypatch.setattr(blender_cache, "find_build",
                        lambda version, platform_id, cache_file: asked.append((version, cache_file)))
    return asked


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


def _swept_env(tmp_path, cache):
    env = _manager_env(tmp_path, wanted=(GOOD,))
    blender_cache.prepare(env, cache)
    (blender_cache.manager_cache_root(env) / blender_cache.SWEEP_MARKER).rmdir()
    return env


def test_a_cold_cache_leaves_the_download_to_the_manager(tmp_path, platform_id, lookups):
    """#227: the release list is asked without a cache; nothing is downloaded or seeded."""
    cache = tmp_path / "cache"
    env = _swept_env(tmp_path, cache)

    assert blender_cache.seed(env, cache) is False

    assert lookups == [(GOOD, None)]
    assert not (blender_cache.manager_cache_root(env) / GOOD).exists()
    assert not (cache / GOOD).exists()


def test_an_unreachable_release_list_ends_the_session_with_the_http_status(tmp_path, platform_id, monkeypatch):
    """#227: a 403 on the release list stops the whole run, not each test's job timeout."""
    def forbidden(*args, **kwargs):
        raise AllSourcesFailedError("Blender", [("https://download.blender.org/release/", "HTTP 403")])

    monkeypatch.setattr(blender_cache, "find_build", forbidden)
    cache = tmp_path / "cache"
    env = _swept_env(tmp_path, cache)

    with pytest.raises(pytest.exit.Exception, match="download.blender.org: HTTP 403") as stopped:
        blender_cache.seed(env, cache)

    assert stopped.value.returncode == 1


def test_the_workers_install_failure_line_is_the_one_looked_for(tmp_path, monkeypatch, caplog):
    """#227: the real install, with the manager and every source failing, logs what ``INSTALL_FAILED_LINE``
    matches; a new wording would silently end the fail-fast."""
    def every_source_failed(*args, **kwargs):
        raise AllSourcesFailedError("Blender", [("https://download.blender.org/release/", "HTTP 403")])

    tool_manager = blender_install.tool_manager_instance
    monkeypatch.setattr(blender_install, "_version_locks", {})
    monkeypatch.setattr(blender_staging.owner_lock, "acquire_for_process", lambda folder: True)
    monkeypatch.setattr(tool_manager, "get_blender_executable_path", lambda version: None)
    monkeypatch.setattr(tool_manager, "_installed_exe_path", lambda version: None)
    monkeypatch.setattr(tool_manager, "_create_tools_directory_if_not_exists", lambda: None)
    monkeypatch.setattr(tool_manager, "blender_dir", tmp_path)
    monkeypatch.setattr(blender_install, "current_platform_id", lambda: "linux-x64")
    monkeypatch.setattr(blender_install.blender_from_manager, "fetch",
                        lambda *args, **kwargs: ManagerResult(ManagerAnswer.UNAVAILABLE, state="failed"))
    monkeypatch.setattr(blender_install, "find_build", every_source_failed)

    result = blender_install.install(GOOD, blocking=True)

    assert result.outcome is blender_install.InstallOutcome.FAILED
    assert blender_cache.INSTALL_FAILED_LINE.search(caplog.text)


def test_the_blender_wait_ends_when_the_worker_logs_a_download_failure():
    """#227: a worker that cannot get Blender ends the wait at once, with its reason."""
    class Session:
        def get(self, url, **kwargs):
            answer = type("Answer", (), {"status_code": 200})()
            answer.json = lambda: [{"uuid": "u-1", "available_tools": {}}]
            return answer

    line = "Could not install Blender 4.5.8: every source failed: download.blender.org: HTTP 403"

    with pytest.raises(AssertionError, match="HTTP 403"):
        benchmark_seed.wait_for_reported_blender(
            Session(), "https://m", "u-1", timeout=5, read_output=lambda: f"[ERROR] {line}\n")
