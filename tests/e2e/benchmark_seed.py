# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Benchmark rows for e2e workers (BM-20).

A worker that has no stored benchmark row for a live device runs the real
benchmark before its first claim (BM-5). The e2e harness does not want that
in every test, so it writes the rows itself before the worker may claim
(``worker_process.accept_seeded_worker``): while it is pending, or, when the
worker must first get Blender (the manager fetches builds only for accepted
workers, #497), while it is accepted but disabled, enabled after the seed.

The rows carry ``backend = 'SEED'``. A worker that finds its identity or
settings signature different from the seeded one runs its own benchmark and
replaces the row; :func:`assert_seed_untouched` fails the test loudly then.
"""

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone

import requests

from tests.e2e import blender_cache
from tests.e2e.env_config import REPO_ROOT

SEED_BACKEND = "SEED"
LIVE_DEVICES_MARKER = "SETHLANS_LIVE_DEVICES="
LIVE_DEVICES_TIMEOUT_S = 180
BLENDER_INSTALL_WAIT_S = 1200  # a cold worker gets Blender from the manager, which fetches it first
SIGNATURE_WAIT_S = 180  # the worker's next heartbeats (every few seconds) carry its rebuilt profile
SIGNATURE_POLL_S = 2.5
_LIVE_DEVICES_CODE = (
    "import json\n"
    "from sethlans_worker_agent.benchmark import due\n"
    f"print({LIVE_DEVICES_MARKER!r} + json.dumps(due.live_devices()))\n"
)


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30, isolation_level=None)


def default_blender_version(db_path):
    """The ``resolved_version`` of the manager's default Blender series."""
    with contextlib.closing(_connect(db_path)) as db:
        row = db.execute(
            "SELECT resolved_version FROM workers_supportedblenderversion WHERE is_default = 1").fetchone()
    assert row and row[0], "the manager has no default Blender version to stamp the seeded rows with"
    return row[0]


def seed_benchmarks(db_path, worker_id, devices):
    """Write one ``done`` row per live device for the worker with ``worker_id`` (BM-20).

    ``devices`` is the list ``due.live_devices()`` returns. The Worker row is
    checked by ``id`` and the rows are plain INSERTs in one ``BEGIN IMMEDIATE``
    transaction (a second seed of the same device fails, never replaces).
    """
    version = default_blender_version(db_path)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    with contextlib.closing(_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            found = db.execute("SELECT 1 FROM workers_worker WHERE id = ?", (worker_id,)).fetchone()
            assert found, f"no Worker row with id {worker_id} to seed"
            for device in devices:
                assert device["identity"], f"device {device['device_key']} has no identity to seed"
                db.execute(
                    "INSERT INTO workers_devicebenchmark (worker_id, device_key, identity, settings_sig, backend,"
                    " status, seconds, threads, blender_version, error, measured_at)"
                    " VALUES (?, ?, ?, ?, ?, 'done', 1.0, ?, ?, '', ?)",
                    (worker_id, device["device_key"], device["identity"], device["settings_sig"], SEED_BACKEND,
                     1 if device["device_key"] == "cpu" else None, version, now))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise


def assert_seed_untouched(db_path, worker_id):
    """Teardown check: every row of the worker still has ``backend = 'SEED'`` (and there is at least one)."""
    with contextlib.closing(_connect(db_path)) as db:
        rows = db.execute(
            "SELECT device_key, backend FROM workers_devicebenchmark WHERE worker_id = ?", (worker_id,)).fetchall()
    assert rows, f"worker {worker_id} has no benchmark rows: the seed is gone"
    changed = [(key, backend) for key, backend in rows if backend != SEED_BACKEND]
    assert not changed, (
        f"worker {worker_id} replaced seeded benchmark rows {changed}: it ran its own benchmark, so its live "
        f"identity or settings signature differs from the seeded one")


def wait_for_reported_blender(session, base_url, worker_uuid, timeout=BLENDER_INSTALL_WAIT_S, read_output=None):
    """Wait until the manager's row of the worker lists an installed Blender; the card list needs it (BM-2).

    The executable file appears while the archive is still being extracted into the final folder, so the
    file is no sign of a finished install. The worker's scan leaves out a version still installing
    (``tool_manager.scan_for_local_blenders``) and its heartbeat reports only the scanned versions, so a
    non-empty ``available_tools["blender"]`` on the manager means the extraction is done.

    ``read_output``, when given, returns the worker's log output so far: a logged download failure ends
    the wait at once (#227).
    """
    deadline = time.monotonic() + timeout
    row = None
    last_error = None
    while time.monotonic() < deadline:
        try:
            resp = session.get(f"{base_url}/api/heartbeat/", timeout=10)
            if 400 <= resp.status_code < 500:
                resp.raise_for_status()  # 401/403 and the like never get better: fail at once
            if resp.status_code >= 500:
                last_error = f"HTTP {resp.status_code}"
            else:
                row = next((w for w in resp.json() if w["uuid"] == worker_uuid), None)
                if row and (row.get("available_tools") or {}).get("blender"):
                    return row
        except requests.HTTPError:
            raise
        except (requests.RequestException, ValueError) as exc:
            last_error = repr(exc)
        if read_output is not None:
            blender_cache.fail_if_install_failed(read_output())
        time.sleep(3)
    raise AssertionError(
        f"worker {worker_uuid} reported no installed Blender to the manager within {timeout} s: {row} "
        f"(last request error: {last_error})")


def wait_for_worker_signature(db_path, worker_id, devices, timeout=SIGNATURE_WAIT_S, sleep=time.sleep,
                              clock=time.monotonic):
    """Wait until the worker's own stored settings signature equals the one of the live ``devices`` (BM-20).

    The worker sends its signature on every heartbeat and may rebuild its profile once Blender is
    complete, so the signature the child computed is only a good seed once the worker stores the same
    one. Every live device shares one signature; a different one on any is a harness error. Fails loudly
    with both signatures after ``timeout``.
    """
    assert devices, "no live devices to seed: the worker's device list is empty"
    sigs = {device["settings_sig"] for device in devices}
    assert len(sigs) == 1, f"the live devices carry {len(sigs)} settings signatures, expected one: {devices}"
    wanted = sigs.pop()
    deadline = clock() + timeout
    stored = None
    while True:
        with contextlib.closing(_connect(db_path)) as db:
            row = db.execute("SELECT benchmark_settings_sig FROM workers_worker WHERE id = ?", (worker_id,)).fetchone()
        stored = row[0] if row else None
        if stored == wanted:
            return wanted
        if clock() >= deadline:
            break
        sleep(SIGNATURE_POLL_S)
    raise AssertionError(
        f"worker {worker_id} stores settings signature {stored!r}, the live devices compute {wanted!r}: "
        f"the profile the worker reports differs from the one the seed would carry (waited {timeout} s)")


def live_devices(worker_env):
    """The worker's own ``due.live_devices()``, run in a child with the worker's environment and hardware."""
    env = dict(worker_env)
    paths = [str(REPO_ROOT), str(REPO_ROOT / "worker")]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    run = subprocess.run([sys.executable, "-c", _LIVE_DEVICES_CODE], env=env, capture_output=True, text=True,
                         errors="replace", timeout=LIVE_DEVICES_TIMEOUT_S)
    lines = [line for line in run.stdout.splitlines() if line.startswith(LIVE_DEVICES_MARKER)]
    assert run.returncode == 0 and lines, (
        f"live_devices() failed (exit {run.returncode}):\n{run.stdout[-3000:]}\n{run.stderr[-3000:]}")
    return json.loads(lines[-1][len(LIVE_DEVICES_MARKER):])
