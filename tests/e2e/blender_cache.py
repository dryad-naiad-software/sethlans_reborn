# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The e2e suite's Blender cache, kept across test classes and sessions (#388).

Every render harness starts a fresh manager and worker, so each class used
to download Blender again. The cache, ``CACHE_DIR``, has the layout of the
manager's own Blender cache (``workers.services.blender_cache.paths``):
``<cache>/<version>/<file>`` plus ``<cache>/release_cache.json`` with each
build's official SHA-256. It holds only verified downloads:

* :func:`save` (after the manager has stopped) copies each build from the
  manager's cache root. The manager places a file there only after its
  SHA-256 matched the release list; the copy is hashed again while written
  to a unique ``.part`` file (two sessions may save at once) and renamed
  into the cache only when it matches. Cached versions the manager did not
  have are then removed, so old versions do not pile up.
* :func:`prepare` (before the manager starts) turns the manager's Blender
  cache runner on by dropping ``SETHLANS_DISABLE_RELEASE_FETCH`` (pytest.ini
  sets it for the test process) from the manager's env, gives the manager
  the cached release entries (``release_cache.json``, which the runner's
  sweep keeps) and leaves an empty marker folder in its cache root.
* :func:`seed` (after the manager is up, before the worker starts) waits
  until the runner's first sweep has removed the marker: that sweep, run
  while no worker has registered and no build is wanted, deletes every
  build file in the root (BS-MGR-8). For each version the manager will
  want (its supported versions' ``resolved_version``, read from its
  database) it then hashes the cached build against its entry (a mismatch is removed from the cache, never used) and
  copies it into ``<manager data>/blender/<version>/``. A wanted build the cache lacks is not seeded: the
  manager downloads it through its own code and :func:`save` keeps it. Only the release list is asked
  first, without any cache (#227): when no source answers, the whole session ends at once with each
  source's reason (such as ``HTTP 403``) instead of every test waiting for jobs no worker can start.
  When the worker
  registers, the runner checks the placed file against the entry and marks
  it ready without a download ("is already in place; not downloaded
  again"); the worker fetches it from the manager over its pinned session
  and checks the SHA-256 once more (BS-WK-5). This is the product's own
  path, Blender from the manager. The worker's first ask usually finds the
  build still being checked and waits the product's 60 s before asking
  again (BS-WK-10).

``CACHE_DIR`` is under the home folder so CI can keep it with one
``actions/cache`` path (``~/.cache/sethlans-e2e/blender``) on every OS.
"""

import contextlib
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

import pytest

from shared.blender_sources import (
    BlenderSourcesError, build_file_name, current_platform_id, find_build, is_version, release_cache,
)

logger = logging.getLogger(__name__)

CACHE_DIR = Path.home() / ".cache" / "sethlans-e2e" / "blender"
RELEASE_CACHE_NAME = "release_cache.json"
FETCH_SWITCH = "SETHLANS_DISABLE_RELEASE_FETCH"
REUSED_LINE = "is already in place; not downloaded again."
FROM_MANAGER_LINE = "downloaded from the manager"
# The online download line of ``shared.blender_sources.download``.
ONLINE_LINE = re.compile(r"downloaded from (?!the manager)")
CHUNK_BYTES = 1024 * 1024
SWEEP_MARKER = "e2e-first-sweep-pending"
SWEEP_TIMEOUT = 60
# The worker asks again 60 s after a "fetching" answer (BS-WK-10); a cold manager downloads first.
INSTALL_LINE_TIMEOUT = 600
# The worker's line when neither the manager nor the online sources gave it a build (``blender_install``).
INSTALL_FAILED_LINE = re.compile(r"Could not install Blender [^\r\n]*")


def manager_cache_root(manager_env):
    """The manager's Blender cache root for an env from ``build_manager_env``."""
    return Path(manager_env["SETHLANS_MANAGER_DATA_DIR"]) / "blender"


def _builds(root, platform_id):
    """``(version, path)`` of each build file of ``platform_id`` under ``root``."""
    if not root.is_dir():
        return
    for folder in sorted(root.iterdir()):
        if folder.is_dir() and is_version(folder.name):
            path = folder / build_file_name(folder.name, platform_id)
            if path.is_file():
                yield folder.name, path


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_verified(source, dest, sha256):
    """Copy ``source`` to ``dest`` through a unique ``.part`` file; rename only when the copy hashes to ``sha256``."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".part")
    part = Path(name)
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as src, os.fdopen(handle, "wb") as out:
            for chunk in iter(lambda: src.read(CHUNK_BYTES), b""):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != sha256:
            return False
        os.replace(part, dest)
        return True
    finally:
        part.unlink(missing_ok=True)


def prepare(manager_env, cache_dir=CACHE_DIR):
    """Before the manager starts: turn its Blender cache runner on, give it the cached entries, mark its root."""
    manager_env.pop(FETCH_SWITCH, None)
    root = manager_cache_root(manager_env)
    (root / SWEEP_MARKER).mkdir(parents=True, exist_ok=True)
    cached = Path(cache_dir) / RELEASE_CACHE_NAME
    if cached.is_file():
        shutil.copyfile(cached, root / RELEASE_CACHE_NAME)


def _wait_for_first_sweep(root, timeout):
    deadline = time.monotonic() + timeout
    while (root / SWEEP_MARKER).exists():
        if time.monotonic() >= deadline:
            raise AssertionError(f"the manager's Blender cache runner did not sweep {root} within {timeout} s")
        time.sleep(0.2)


def _wanted_versions(manager_env):
    """The ``resolved_version`` of every supported series in the manager's SQLite database (BS-MGR-4)."""
    uri = Path(manager_env["SETHLANS_DB_NAME"]).resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute("SELECT resolved_version FROM workers_supportedblenderversion").fetchall()
    return sorted({value for (value,) in rows if value and is_version(value)})


def _cached_entry(cache_dir, version, platform_id):
    """The release entry of the cached, verified build; None when there is none (a mismatch is removed)."""
    path = cache_dir / version / build_file_name(version, platform_id)
    if not path.is_file():
        return None
    entry = release_cache.lookup(cache_dir / RELEASE_CACHE_NAME, version, platform_id)
    if entry is None or _sha256(path) != entry.sha256:
        logger.warning("Blender cache: removing %s, it does not match its release entry.", path)
        path.unlink()
        return None
    return entry


def _preflight(version, platform_id):
    """Ask the release list, with no cache, for a build the manager is to download; end the session when
    it gives no answer (#227)."""
    try:
        find_build(version, platform_id, cache_file=None)
    except BlenderSourcesError as exc:
        pytest.exit(f"E2E stopped: cannot get Blender {version} for {platform_id}, "
                    f"so no render job could ever start. {exc}", returncode=1)


def seed(manager_env, cache_dir=CACHE_DIR, timeout=SWEEP_TIMEOUT):
    """After :func:`prepare` and the manager's start, before the worker's: hand over the wanted verified builds.

    Returns True when at least one build was seeded (the manager will not
    download it). For a wanted build missing from the cache the release list
    must answer, else the pytest session ends (#227).
    """
    root = manager_cache_root(manager_env)
    _wait_for_first_sweep(root, timeout)
    platform_id = current_platform_id()
    if platform_id is None:
        return False
    cache_dir = Path(cache_dir)
    seeded = False
    for version in _wanted_versions(manager_env):
        entry = _cached_entry(cache_dir, version, platform_id)
        if entry is None:
            _preflight(version, platform_id)
            continue
        path = cache_dir / version / entry.file
        (root / version).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, root / version / path.name)
        release_cache.merge(root / RELEASE_CACHE_NAME, version, {platform_id: entry})
        seeded = True
    return seeded


def save(manager_env, cache_dir=CACHE_DIR):
    """Copy each verified build of the stopped manager that the cache lacks into the cache; prune the rest."""
    platform_id = current_platform_id()
    if platform_id is None:
        return
    cache_dir, root = Path(cache_dir), manager_cache_root(manager_env)
    builds = list(_builds(root, platform_id))
    for version, path in builds:
        dest = cache_dir / version / path.name
        entry = release_cache.lookup(root / RELEASE_CACHE_NAME, version, platform_id)
        if dest.is_file() or entry is None:
            continue
        if _copy_verified(path, dest, entry.sha256):
            release_cache.merge(cache_dir / RELEASE_CACHE_NAME, version, {platform_id: entry})
            logger.info("Blender cache: saved %s for the next classes.", dest)
        else:
            logger.warning("Blender cache: %s does not match its release entry; not saved.", path)
    if builds:  # a manager stopped before it had a build says nothing about what is still wanted
        _prune(cache_dir, {version for version, _ in builds})


def _prune(cache_dir, kept):
    """Remove the cached versions not in ``kept``."""
    for folder in sorted(cache_dir.iterdir()):
        if folder.is_dir() and is_version(folder.name) and folder.name not in kept:
            logger.info("Blender cache: removing %s, no longer wanted.", folder)
            shutil.rmtree(folder)


def wait_for_worker_fetch(read_output, timeout=INSTALL_LINE_TIMEOUT):
    """Poll ``read_output()`` until the worker logs where its Blender came from; returns that output."""
    deadline = time.monotonic() + timeout
    while True:
        text = read_output()
        if FROM_MANAGER_LINE in text or ONLINE_LINE.search(text):
            return text
        if time.monotonic() >= deadline:
            raise AssertionError(f"the worker logged no Blender download within {timeout} s")
        time.sleep(2)


def fail_if_install_failed(worker_output):
    """Raise at once when the worker logged that it could not get Blender (#227)."""
    found = INSTALL_FAILED_LINE.search(worker_output)
    if found:
        raise AssertionError(f"the worker cannot get Blender, so it will take no job: {found.group(0)}")


def manager_log(manager_env):
    """The text of the manager's log files (``manager.log`` and its rotated copies)."""
    logs = Path(manager_env["SETHLANS_MANAGER_DATA_DIR"]) / "logs"
    return "\n".join(path.read_text(encoding="utf-8", errors="replace")
                     for path in sorted(logs.glob("manager.log*")))
