# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Worker subprocess lifecycle for E2E tests.

Spawns the worker agent and provides a readiness probe (heartbeat
list). Split out of ``process_manager`` so the file stays under the
project's 300-line cap.
"""

import logging
import platform
import subprocess
import sys
import time

from tests.e2e import benchmark_seed
from tests.e2e.env_config import WORKER_ENTRY
from tests.e2e.log_capture import open_log_files

logger = logging.getLogger(__name__)


def start_worker(env):
    """
    Start the worker agent as a subprocess.

    Stdin is a closed ``PIPE`` (immediate EOF): the worker never reads
    it, and with no terminal attached it behaves as under a service
    manager. It enrolls at start from ``SETHLANS_WORKER_ENROLLMENT_KEY``
    (setup-rebuild FR-WK-6).

    Returns:
        subprocess.Popen: The worker process.
    """
    cmd = [sys.executable, "-u", WORKER_ENTRY, "--loglevel", "DEBUG"]
    stdout_f, stderr_f = open_log_files("worker")
    unbuffered_env = dict(env, PYTHONUNBUFFERED="1")
    popen_kwargs = {
        "env": unbuffered_env,
        "stdin": subprocess.PIPE,
        "stdout": stdout_f,
        "stderr": stderr_f,
    }
    if platform.system() == "Windows":
        popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    proc = subprocess.Popen(cmd, **popen_kwargs)
    proc.stdin.close()  # Immediate EOF
    proc._log_files = (stdout_f, stderr_f)
    logger.info("Started worker (PID %d)", proc.pid)
    return proc


def accept_pending_workers(session, base_url):
    """
    Accept every worker the admin list shows as pending (WM-ENR-2, WM-ADM-1).

    A worker that enrolls with the key starts pending: its poll is empty
    and its claims are refused until an admin accepts it. This does what
    the admin does, through ``POST /api/heartbeat/<uuid>/accept/`` on the
    admin ``session`` (CSRF header and Referer already set by
    ``admin_login``). A worker set up with the manager is accepted at once
    and is skipped.

    Returns:
        list[dict]: The worker rows this call accepted (the API answers).
    """
    resp = session.get(f"{base_url}/api/heartbeat/", timeout=10)
    resp.raise_for_status()
    accepted = []
    for worker in resp.json():
        if worker.get("approval") != "pending":
            continue
        answer = session.post(
            f"{base_url}/api/heartbeat/{worker['uuid']}/accept/", timeout=10,
            json={"verify_code": worker["verify_code"]},  # the code the admin compares (WM-ID-5)
        )
        assert answer.status_code == 200, (
            f"Accepting worker {worker['uuid']} failed: "
            f"{answer.status_code} {answer.text}"
        )
        assert answer.json()["approval"] == "accepted", answer.text
        accepted.append(answer.json())
    return accepted


def wait_for_worker(session, base_url, timeout=180, accept=True):
    """
    Poll the heartbeat list until a worker is enrolled and accepted.

    A key-enrolled worker is pending first (WM-ENR-2); with ``accept``
    (the default) it is accepted through the admin API (WM-ADM-1), the one
    shared place where the E2E harness does it. Pass ``accept=False`` to
    wait for the pending row and leave it pending.

    Returns:
        dict: The first worker record in the wanted approval state.
    """
    wanted = "accepted" if accept else "pending"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if accept:
                accept_pending_workers(session, base_url)
            resp = session.get(
                f"{base_url}/api/heartbeat/", timeout=5,
            )
            if resp.status_code == 200:
                found = [
                    w for w in resp.json() if w.get("approval") == wanted
                ]
                if found:
                    logger.info(
                        "Worker enrolled (%s): %s", wanted,
                        found[0].get("hostname"),
                    )
                    return found[0]
        except AssertionError:
            raise
        except Exception:
            pass
        time.sleep(2)
    raise TimeoutError(
        f"No {wanted} worker appeared within {timeout}s"
    )


def accept_seeded_worker(session, base_url, worker_data_dir, worker_env, db_path, timeout=180, wait_blender=True):
    """
    Seed the worker's benchmark rows while it is pending, then accept it (BM-20).

    Ties the seed and the Accept to this worker only, never to "a pending
    row": the worker's own ``worker_uuid`` comes from its ``config.json``,
    the row with that uuid gives the ``id`` to seed and the ``verify_code``
    to accept with (a re-enrollment in between changes the code and Accept
    answers 409). The devices come from the worker's own
    ``benchmark.due.live_devices()``, run once its Blender is installed
    (the card list needs it; ``wait_blender=False`` for a harness whose worker
    gets no Blender). The first answer that says ``accepted`` is
    made after the seed committed, so no device is ever due.

    Returns:
        dict: The accepted worker row (the Accept answer).
    """
    # Imported here: ``enrollment_helpers`` imports ``process_manager``, which imports this module.
    from tests.e2e.enrollment_helpers import resolve_worker_config_path, wait_for_worker_config
    config = wait_for_worker_config(resolve_worker_config_path(worker_data_dir), timeout=timeout)
    worker_uuid = config.get("worker_uuid") or (config.get("worker") or {}).get("worker_uuid")
    assert worker_uuid, f"the worker's config.json holds no worker_uuid: {sorted(config)}"
    deadline = time.monotonic() + timeout
    row = None
    while row is None and time.monotonic() < deadline:
        resp = session.get(f"{base_url}/api/heartbeat/", timeout=10)
        resp.raise_for_status()
        row = next((w for w in resp.json() if w["uuid"] == worker_uuid), None)
        if row is None:
            time.sleep(1)
    assert row is not None, f"no worker row with uuid {worker_uuid} within {timeout}s"
    assert row["approval"] == "pending", f"worker {worker_uuid} is {row['approval']}, not pending"
    if wait_blender:
        benchmark_seed.wait_for_blender_install(worker_data_dir)
    benchmark_seed.seed_benchmarks(db_path, row["id"], benchmark_seed.live_devices(worker_env))
    answer = session.post(
        f"{base_url}/api/heartbeat/{worker_uuid}/accept/", timeout=10, json={"verify_code": row["verify_code"]},
    )
    assert answer.status_code == 200, f"Accepting worker {worker_uuid} failed: {answer.status_code} {answer.text}"
    assert answer.json()["approval"] == "accepted", answer.text
    return answer.json()
