# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Manager + worker harness for the worker management E2E flows (WM-ADM-2, WM-ADM-5).

Builds on ``WorkerStopHarness`` (one manager, one worker with its web UI on
free loopback ports, CPU only, real Blender). Adds a second worker process
with its own data folder (so its own machine id), the admin actions
(Disable, Enable, Remove), a restart of the manager on the same database,
and a read of the worker page's manager state.

Every per-user folder of both workers and of the manager lies under the
test's own temp folder (``tests.e2e.scratch_home``); ``assert_scratch``
checks it. Blender runs with ``--factory-startup`` (set by the worker) and
its user folders (``APPDATA``, ``LOCALAPPDATA``, ``HOME``) come from the
worker's scratch environment.

The base class name does not start with ``Test`` so pytest does not collect it.
"""

import time
from pathlib import Path

import psutil
import requests

from tests.e2e import worker_stop_procs as procs
from tests.e2e.benchmark_seed import assert_seed_untouched
from tests.e2e.helpers import admin_login
from tests.e2e.process_manager import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    build_worker_env,
    find_free_port,
    kill_process_tree,
    start_manager,
    start_worker,
    wait_for_manager,
)
from tests.e2e.scratch_home import PER_USER_VARS
from tests.e2e.worker_process import accept_pending_workers, accept_seeded_worker
from tests.e2e.worker_stop_harness import UI_PASSWORD, WorkerStopHarness
from tests.e2e.worker_ui_env import enable_worker_ui

QUICK_RENDER_SETTINGS = {
    "cycles.samples": 8,
    "cycles.use_adaptive_sampling": False,
    "cycles.use_denoising": False,
    "render.resolution_x": 320,
    "render.resolution_y": 180,
    "render.resolution_percentage": 100,
}


class WorkerMgmtHarness(WorkerStopHarness):
    """The stop harness plus a second worker and the admin actions."""

    second_proc = None
    second_env = None
    second_data_dir = None
    second_ui_upstream_port = None
    second_seeded_worker_id = None

    # --- isolation ---

    @classmethod
    def assert_scratch(cls, env):
        """Every per-user folder in ``env`` lies under this test's temp folder."""
        root = cls.temp_dir.resolve()
        for name in PER_USER_VARS:
            if name in env:
                assert Path(env[name]).resolve().is_relative_to(root), f"{name}={env[name]} is outside {root}"

    # --- second worker ---

    @classmethod
    def start_second_worker(cls):
        """Start a second worker with its own data folder (its own machine id), UI on free ports."""
        cls.second_data_dir = cls.temp_dir / "worker2_data"
        env = build_worker_env(
            cls.manager_env["SETHLANS_SECURITY_ENROLLMENT_KEY"], "127.0.0.1", cls.port,
            worker_data_dir=cls.second_data_dir,
        )
        cls.second_env = env
        cls.second_ui_upstream_port = find_free_port()
        enable_worker_ui(env, cls.second_ui_upstream_port, UI_PASSWORD)
        cls.assert_scratch(env)
        cls.second_proc = start_worker(env)
        cls.all_worker_procs.append(cls.second_proc)
        return cls.second_proc

    def accept_second_worker(self):
        """Accept the second worker with seeded benchmark rows (BM-20), so it runs no benchmark before it claims."""
        row = accept_seeded_worker(
            self.session, self.base_url, self.second_data_dir, self.second_env, self.db_path,
            worker_proc=self.second_proc, manager_proc=self.manager_proc)
        self.second_seeded_worker_id = row["id"]
        return row

    def assert_second_seed_untouched(self):
        """BM-20: the second worker ran no benchmark of its own either (its seeded rows are unchanged)."""
        assert self.second_seeded_worker_id is not None, "no second worker was seeded"
        assert_seed_untouched(self.db_path, self.second_seeded_worker_id)

    # --- manager API ---

    def worker_rows(self):
        resp = self.session.get(f"{self.base_url}/api/heartbeat/", timeout=30)
        resp.raise_for_status()
        return resp.json()

    def row_by_id(self, worker_id):
        rows = [w for w in self.worker_rows() if w["id"] == worker_id]
        return rows[0] if rows else None

    def wait_for_accepted_workers(self, count, timeout):
        """Accept pending workers until ``count`` are accepted and report an installed Blender."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            accept_pending_workers(self.session, self.base_url)
            ready = [w for w in self.worker_rows()
                     if w["approval"] == "accepted" and (w.get("available_tools") or {}).get("blender")]
            if len(ready) >= count:
                return ready
            time.sleep(2)
        raise AssertionError(f"Fewer than {count} accepted workers with Blender within {timeout}s: {self.worker_rows()}")

    def worker_action(self, row, action):
        resp = self.session.post(f"{self.base_url}/api/heartbeat/{row['uuid']}/{action}/", timeout=30)
        assert resp.status_code == 200, f"{action} failed: {resp.status_code} {resp.text}"
        return resp.json()

    def remove_worker(self, row):
        resp = self.session.delete(f"{self.base_url}/api/heartbeat/{row['uuid']}/", timeout=30)
        assert resp.status_code == 204, f"remove failed: {resp.status_code} {resp.text}"

    def restart_manager(self):
        """Kill the manager (and its Caddy) and start it again on the same database and port."""
        kill_process_tree(self.manager_proc)
        cls = type(self)
        cls.manager_proc = start_manager(self.manager_env, self.port)
        wait_for_manager(self.base_url, proc=cls.manager_proc)
        admin_login(self.session, self.base_url, ADMIN_USERNAME, ADMIN_PASSWORD)

    # --- observation ---

    @staticmethod
    def manager_state(upstream_port):
        """The worker page's manager state (``GET /api/status`` on its loopback upstream)."""
        resp = requests.get(f"http://127.0.0.1:{upstream_port}/api/status", timeout=10)
        resp.raise_for_status()
        return resp.json()["worker"]["manager_state"]

    @staticmethod
    def wait_until_gone(renders, timeout):
        """Seconds until every Blender process in ``renders`` has ended; fails after ``timeout``."""
        start = time.monotonic()
        _gone, alive = psutil.wait_procs(renders, timeout=timeout)
        assert not alive, f"Blender still running {timeout}s later: {procs.describe(alive)}"
        return time.monotonic() - start
