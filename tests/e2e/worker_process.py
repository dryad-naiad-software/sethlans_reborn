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
from tests.e2e.log_capture import open_log_files, peek_log_files
from tests.e2e.worker_diagnosis import explained, fail_if_exited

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
    # PYTHONFAULTHANDLER: a silent worker can be made to write its thread stacks (#669).
    unbuffered_env = dict(env, PYTHONUNBUFFERED="1", PYTHONFAULTHANDLER="1")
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


def wait_for_worker(session, base_url, timeout=180, accept=True, worker_proc=None, manager_proc=None):
    """
    Poll the heartbeat list until a worker is enrolled and accepted.

    A key-enrolled worker is pending first (WM-ENR-2); with ``accept``
    (the default) it is accepted through the admin API (WM-ADM-1), the one
    shared place where the E2E harness does it. Pass ``accept=False`` to
    wait for the pending row and leave it pending.

    With ``worker_proc`` an exit of the worker ends the wait at once, and any failure carries the
    diagnosis of the processes given (#669; a worker still running is ended to get its stacks).

    Returns:
        dict: The first worker record in the wanted approval state.
    """
    with explained(worker_proc, manager_proc):
        return _wait_for_worker(session, base_url, timeout, accept, worker_proc)


def _wait_for_worker(session, base_url, timeout, accept, worker_proc):
    wanted = "accepted" if accept else "pending"
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            if accept:
                accept_pending_workers(session, base_url)
            resp = session.get(
                f"{base_url}/api/heartbeat/", timeout=5,
            )
            last_error = None if resp.status_code == 200 else f"HTTP {resp.status_code}"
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
        except Exception as exc:
            last_error = repr(exc)
        fail_if_exited(worker_proc, f"its {wanted} row on the manager")
        time.sleep(2)
    raise TimeoutError(
        f"No {wanted} worker appeared within {timeout}s (last request error: {last_error})"
    )


def accept_seeded_worker(session, base_url, worker_data_dir, worker_env, db_path, timeout=180, wait_blender=True,
                         worker_proc=None, manager_proc=None):
    """
    Seed the worker's benchmark rows before it can claim, then leave it accepted and enabled (BM-20).

    With ``wait_blender`` the order is disable, accept, wait until the manager shows the worker's
    Blender as installed, compute the live devices, wait until the worker stores their settings
    signature, seed, enable: the manager fetches Blender builds only for accepted workers (#497), so
    waiting for Blender while the worker is pending never ends, and a disabled worker starts no
    benchmark of its own. The worker reports a Blender only once its extraction is done, so the
    live devices never come from a half-extracted install. Without ``wait_blender`` the rows are
    seeded while the worker is pending, then it is accepted.

    Ties the seed and the Accept to this worker only, never to "a pending
    row": the worker's own ``worker_uuid`` comes from its ``config.json``,
    the row with that uuid gives the ``id`` to seed and the ``verify_code``
    to accept with (a re-enrollment in between changes the code and Accept
    answers 409). The devices come from the worker's own
    ``benchmark.due.live_devices()``, run once its Blender is reported installed
    (the card list needs it; ``wait_blender=False`` for a harness whose worker
    gets no Blender). No answer that lets the worker claim comes before the
    seed committed, so no device is ever due.

    With ``worker_proc``, a Blender download failure in that worker's log ends the Blender wait at once (#227),
    an exit of the worker ends every wait at once, and any failure carries the worker's output and thread
    stacks (#669; a worker still running is ended to get them); with ``manager_proc`` also the manager's side.

    Returns:
        dict: The accepted worker row (the Enable answer, or the Accept answer without ``wait_blender``).
    """
    with explained(worker_proc, manager_proc):
        # Imported here: ``enrollment_helpers`` imports ``process_manager``, which imports this module.
        from tests.e2e.enrollment_helpers import resolve_worker_config_path, wait_for_worker_config
        config = wait_for_worker_config(
            resolve_worker_config_path(worker_data_dir), timeout=timeout, worker_proc=worker_proc)
        worker_uuid = config.get("worker_uuid") or (config.get("worker") or {}).get("worker_uuid")
        assert worker_uuid, f"the worker's config.json holds no worker_uuid: {sorted(config)}"
        deadline = time.monotonic() + timeout
        row = None
        while row is None and time.monotonic() < deadline:
            resp = session.get(f"{base_url}/api/heartbeat/", timeout=10)
            resp.raise_for_status()
            row = next((w for w in resp.json() if w["uuid"] == worker_uuid), None)
            if row is None:
                fail_if_exited(worker_proc, "its row on the manager")
                time.sleep(1)
        assert row is not None, f"no worker row with uuid {worker_uuid} within {timeout}s"
        assert row["approval"] == "pending", f"worker {worker_uuid} is {row['approval']}, not pending"
        if not wait_blender:
            benchmark_seed.seed_benchmarks(db_path, row["id"], benchmark_seed.live_devices(worker_env))
            return _accept(session, base_url, row)
        # The manager fetches Blender only for an accepted worker (#497), so the worker must be accepted
        # before its Blender can arrive. Disabled first: a disabled worker polls nothing and starts no
        # benchmark (the benchmark pump runs after the polling gate), so the seed is in before it could.
        _post_action(session, base_url, worker_uuid, "disable")
        _accept(session, base_url, row)
        benchmark_seed.wait_for_reported_blender(
            session, base_url, worker_uuid, read_output=_blender_wait_reader(worker_proc))
        devices = benchmark_seed.live_devices(worker_env)
        benchmark_seed.wait_for_worker_signature(
            db_path, row["id"], devices, sleep=_sleep_while_running(worker_proc))
        benchmark_seed.seed_benchmarks(db_path, row["id"], devices)
        enabled = _post_action(session, base_url, worker_uuid, "enable")
        assert enabled["approval"] == "accepted" and not enabled["disabled"], enabled
        return enabled


def _blender_wait_reader(worker_proc):
    """The log reader of the Blender wait, which also ends it when the worker has exited; None without one."""
    if worker_proc is None:
        return None

    def read_output():
        fail_if_exited(worker_proc, "its Blender to be installed")
        return "\n".join(peek_log_files(worker_proc))
    return read_output


def _sleep_while_running(worker_proc):
    """The ``sleep`` of the signature wait: it ends the wait when the worker has exited."""
    def sleep(seconds):
        fail_if_exited(worker_proc, "its stored settings signature")
        time.sleep(seconds)
    return sleep


def _post_action(session, base_url, worker_uuid, action):
    """POST an admin action (``disable``/``enable``) for the worker; return the worker row."""
    answer = session.post(f"{base_url}/api/heartbeat/{worker_uuid}/{action}/", timeout=10)
    assert answer.status_code == 200, f"{action} of worker {worker_uuid} failed: {answer.status_code} {answer.text}"
    return answer.json()


def _accept(session, base_url, row):
    """Accept the pending worker ``row`` with its verify code; return the accepted row."""
    answer = session.post(
        f"{base_url}/api/heartbeat/{row['uuid']}/accept/", timeout=10, json={"verify_code": row["verify_code"]},
    )
    assert answer.status_code == 200, f"Accepting worker {row['uuid']} failed: {answer.status_code} {answer.text}"
    assert answer.json()["approval"] == "accepted", answer.text
    return answer.json()
