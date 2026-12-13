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
