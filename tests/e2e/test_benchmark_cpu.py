# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
E2E: the real CPU benchmark, without the test seed (BM-6, BM-7, BM-8, BM-10, BM-12, BM-16).

Every other e2e worker is seeded (``accept_seeded_worker``, BM-20) so it runs no benchmark.
This one is not: a CPU-only worker enrolls, a Cycles job is already QUEUED, and the admin
accepts it the way the Workers page does. Real processes: the manager (Waitress + Caddy), the
worker agent and Blender. Linux only, like the setup render test.

* BM-6, BM-7, BM-8, BM-12: after acceptance it runs the CPU benchmark and the manager stores a
  ``cpu`` row with ``seconds > 0``, the worker's Blender version, backend ``CPU`` and its thread count.
* BM-10: the worker claims the QUEUED job only after that row is stored (the job's ``started_at``
  is not before the row's ``measured_at``, both stamped by the manager's clock).
* BM-16: the worker list (``/api/heartbeat/``, what the Workers page reads) shows the row.
"""

import contextlib
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime

import pytest

from tests.e2e.benchmark_seed import default_blender_version
from tests.e2e.core_workflows_harness import FAST_RENDER_SETTINGS, CoreWorkflowsHarness
from tests.e2e.helpers import poll_for_completion, verify_image_output
from tests.e2e.worker_process import accept_pending_workers, wait_for_worker

logger = logging.getLogger(__name__)

BENCHMARK_HERE = sys.platform.startswith("linux") or os.environ.get("SETHLANS_E2E_BENCHMARK_CPU") == "1"

ENROLL_TIMEOUT = 180
COLD_START_TIMEOUT = 1800  # the manager fetches Blender for the accepted worker, which installs it, then benchmarks
RENDER_TIMEOUT = 600
BOOT_MARGIN = 600  # manager and worker start, project and scene upload
POLL_SECONDS = 2

pytestmark = [
    pytest.mark.timeout(ENROLL_TIMEOUT + COLD_START_TIMEOUT + RENDER_TIMEOUT + BOOT_MARGIN, method="thread"),
    pytest.mark.skipif(not BENCHMARK_HERE, reason="the real CPU benchmark e2e runs on Linux only; "
                                                  "SETHLANS_E2E_BENCHMARK_CPU=1 runs it here"),
]

_COLUMNS = "device_key, status, seconds, threads, blender_version, backend, measured_at, error"


def _rows(db_path):
    """Every stored benchmark row as a tuple of ``_COLUMNS``."""
    uri = db_path.resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        return db.execute(f"SELECT {_COLUMNS} FROM workers_devicebenchmark").fetchall()


class TestCpuBenchmarkWithoutSeed(CoreWorkflowsHarness):
    """One manager and one CPU-only worker that is NOT seeded; a Cycles job is queued before acceptance."""

    seed_worker = False

    @classmethod
    def worker_env_overrides(cls):
        return {"SETHLANS_COMPUTE_METHOD": "cpu"}  # no card: the only live device is the CPU

    def _worker_row(self, worker_id):
        resp = self.session.get(f"{self.base_url}/api/heartbeat/", timeout=30)
        resp.raise_for_status()
        row = next((w for w in resp.json() if w["id"] == worker_id), None)
        assert row is not None, f"worker {worker_id} is not in the worker list"
        return row

    def _job(self, job_id):
        resp = self.session.get(f"{self.base_url}/api/jobs/{job_id}/", timeout=30)
        resp.raise_for_status()
        return resp.json()

    def _wait_until_claimed(self, job_id, worker_id):
        """Poll until the job leaves QUEUED; fail at once if the CPU benchmark failed. Returns job and rows."""
        deadline = time.monotonic() + COLD_START_TIMEOUT
        while time.monotonic() < deadline:
            job = self._job(job_id)
            rows = _rows(self.db_path)
            failed = [r for r in rows if r[1] == "failed"]
            assert not failed, f"the benchmark failed: {failed}"
            if job["status"] != "QUEUED":
                assert job["assigned_worker"] == worker_id, job
                return job, rows
            assert job["started_at"] is None and job["assigned_worker"] is None, job
            time.sleep(POLL_SECONDS)
        raise AssertionError(f"the QUEUED job was not claimed within {COLD_START_TIMEOUT}s: {self._job(job_id)}")

    def test_cpu_benchmark_runs_before_first_claim(self):
        """BM-6/7/8, BM-10, BM-12, BM-16: the CPU benchmark runs for an accepted worker, then it claims."""
        resp = self.session.post(f"{self.base_url}/api/jobs/", json={
            "name": "benchmark_gate",
            "asset_id": self.scene_asset_id,
            "output_file_pattern": "renders/benchmark_gate_####.png",
            "start_frame": 1,
            "end_frame": 1,
            "render_engine": "CYCLES",
            "render_device": "CPU",
            "render_settings": FAST_RENDER_SETTINGS,
        }, timeout=30)
        assert resp.status_code == 201, resp.text
        job_id = resp.json()["id"]
        assert self._job(job_id)["status"] == "QUEUED"

        pending = wait_for_worker(self.session, self.base_url, timeout=ENROLL_TIMEOUT, accept=False,
                                  worker_proc=self.worker_proc, manager_proc=self.manager_proc)
        worker_id = pending["id"]
        accepted = accept_pending_workers(self.session, self.base_url)
        assert [w["id"] for w in accepted] == [worker_id], accepted

        claimed, rows_at_claim = self._wait_until_claimed(job_id, worker_id)
        assert [r[0] for r in rows_at_claim] == ["cpu"], (
            f"the job was claimed without exactly one cpu row stored (a CPU-only worker has no other): {rows_at_claim}")
        row = rows_at_claim[0]
        _key, status, seconds, threads, version, backend, _measured, _error = row
        assert status == "done" and seconds and seconds > 0, row
        assert backend == "CPU", row
        assert threads and threads > 0, row
        assert version == default_blender_version(self.db_path), row

        # BM-10: the row's stored time is not after the claim's, both by the manager's clock.
        items = self._worker_row(worker_id)["benchmark_display"]
        item = next((i for i in items if i["device_key"] == "cpu"), None)
        assert item is not None, f"the worker list shows no cpu item: {items}"
        assert claimed["started_at"], claimed
        assert datetime.fromisoformat(item["measured_at"]) <= datetime.fromisoformat(claimed["started_at"]), (
            f"claimed at {claimed['started_at']}, before the row was stored at {item['measured_at']}")

        # BM-16: the Workers list shows the row.
        assert item["status"] == "done" and item["seconds"] == pytest.approx(seconds), item
        assert item["backend"] == "CPU" and item["threads"] == threads, item
        assert item["blender_version"] == version and item["settings_reported"] is True, item

        result = poll_for_completion(self.session, f"{self.base_url}/api/jobs/{job_id}/", timeout=RENDER_TIMEOUT)
        assert result["status"] == "DONE", result
        verify_image_output(self.session, result["output_file"], self.base_url)
        assert _rows(self.db_path) == [row], "the benchmark row changed after the claim: the worker ran it again"
