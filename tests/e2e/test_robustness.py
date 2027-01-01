# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
E2E robustness tests.

Tests queue draining (multiple jobs processed serially) and paused
project exclusion (jobs from paused projects are not claimed).
"""

import logging
import tempfile
import time
from pathlib import Path

import pytest

from tests.e2e import blender_cache
from tests.e2e.helpers import (
    admin_login,
    poll_for_completion,
)
from tests.e2e.log_capture import peek_log_files
from tests.e2e.setup_guard import run_guarded_setup
from tests.e2e.process_manager import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    REPO_ROOT,
    build_manager_env,
    build_worker_env,
    find_free_port,
    generate_secrets,
    kill_process_tree,
    manager_session,
    setup_database,
    start_manager,
    start_worker,
    wait_for_manager,
)
from tests.e2e.benchmark_seed import assert_seed_untouched
from tests.e2e.worker_process import accept_seeded_worker
from tests.e2e.tree_cleanup import remove_tree

logger = logging.getLogger(__name__)

TEST_SCENE = REPO_ROOT / "tests" / "assets" / "test_scene.blend"

FAST_RENDER_SETTINGS = {
    "cycles.samples": 4,
    "render.resolution_x": 128,
    "render.resolution_y": 128,
    "render.resolution_percentage": 100,
}


class TestRobustness:
    """Robustness tests for queue draining and paused projects."""

    # Safe partial state for teardown_class (#457).
    manager_proc = None
    worker_proc = None
    manager_env = None
    temp_dir = None
    seeded_worker_id = None  # the worker row whose benchmark rows were seeded (BM-20)

    @classmethod
    def setup_class(cls):
        """Start a fresh manager and worker pair (cleans up if boot fails, #457)."""
        run_guarded_setup(cls, cls._boot_stack)

    @classmethod
    def _boot_stack(cls):
        cls.manager_stdout = ""
        cls.manager_stderr = ""
        cls.worker_stdout = ""
        cls.worker_stderr = ""

        cls.port = find_free_port()
        cls.base_url = f"https://127.0.0.1:{cls.port}"
        cls.test_secrets = generate_secrets()

        cls.temp_dir = Path(tempfile.mkdtemp(prefix="e2e_robust_"))
        cls.db_path = cls.temp_dir / "test_e2e_db.sqlite3"
        cls.media_root = cls.temp_dir / "media"
        cls.media_root.mkdir(parents=True, exist_ok=True)

        cls.manager_env = build_manager_env(
            cls.db_path, cls.media_root,
            cls.test_secrets["enrollment_key"],
            cls.test_secrets["secret_key"],
            cls.port,
        )
        blender_cache.prepare(cls.manager_env)
        cls.worker_data_dir = cls.temp_dir / "worker_data"
        cls.worker_env = build_worker_env(
            cls.test_secrets["enrollment_key"],
            "127.0.0.1", cls.port,
            worker_data_dir=cls.worker_data_dir,
        )

        setup_database(cls.manager_env)
        cls.manager_proc = start_manager(cls.manager_env, cls.port)
        wait_for_manager(cls.base_url, proc=cls.manager_proc)
        cls.blender_seeded = blender_cache.seed(cls.manager_env)

        cls.session = manager_session(cls.manager_env)
        admin_login(
            cls.session, cls.base_url, ADMIN_USERNAME, ADMIN_PASSWORD,
        )

        cls.worker_proc = start_worker(cls.worker_env)
        cls.seeded_worker_id = accept_seeded_worker(
            cls.session, cls.base_url, cls.worker_data_dir, cls.worker_env, cls.db_path,
            worker_proc=cls.worker_proc, manager_proc=cls.manager_proc,
        )["id"]

        # Create project and upload asset.
        resp = cls.session.post(
            f"{cls.base_url}/api/projects/",
            json={"name": "Robustness Project"},
            timeout=30,
        )
        assert resp.status_code == 201
        cls.project_id = resp.json()["id"]

        with open(TEST_SCENE, "rb") as f:
            resp = cls.session.post(
                f"{cls.base_url}/api/assets/",
                data={
                    "name": "test_scene.blend",
                    "project": cls.project_id,
                },
                files={
                    "blend_file": (
                        "test_scene.blend", f,
                        "application/octet-stream",
                    ),
                },
                timeout=60,
            )
        assert resp.status_code == 201
        cls.asset_id = resp.json()["id"]

    @classmethod
    def teardown_class(cls):
        """Stop all processes and clean up."""
        try:
            if cls.worker_proc:
                cls.worker_stdout, cls.worker_stderr = kill_process_tree(
                    cls.worker_proc,
                )
        finally:
            try:
                if cls.manager_proc:
                    cls.manager_stdout, cls.manager_stderr = (
                        kill_process_tree(cls.manager_proc)
                    )
            finally:
                try:
                    if cls.manager_env is not None:
                        blender_cache.save(cls.manager_env)
                finally:
                    try:
                        if cls.seeded_worker_id is not None:  # BM-20: the worker ran no benchmark of its own
                            assert_seed_untouched(cls.db_path, cls.seeded_worker_id)
                    finally:
                        if cls.temp_dir is not None:
                            remove_tree(cls.temp_dir)

    def _submit_job(self, name):
        """Helper to submit a simple CPU render job."""
        resp = self.session.post(
            f"{self.base_url}/api/jobs/",
            json={
                "name": name,
                "asset_id": self.asset_id,
                "output_file_pattern": f"renders/{name}_####.png",
                "start_frame": 1,
                "end_frame": 1,
                "render_engine": "CYCLES",
                "render_device": "CPU",
                "render_settings": FAST_RENDER_SETTINGS,
            },
            timeout=30,
        )
        assert resp.status_code == 201, (
            f"Job submission failed: {resp.status_code} {resp.text}"
        )
        return resp.json()["id"]

    def _set_queue_paused(self, paused):
        """Pause or resume the manager's global job queue."""
        action = "pause" if paused else "resume"
        resp = self.session.post(
            f"{self.base_url}/api/queue-settings/{action}/", timeout=30,
        )
        assert resp.status_code == 200, (
            f"Queue {action} failed: {resp.status_code} {resp.text}"
        )
        assert resp.json()["queue_paused"] is paused

    def test_queue_draining(self):
        """Submit multiple jobs and verify all complete serially."""
        job_ids = []
        for i in range(3):
            job_id = self._submit_job(f"drain_{i}")
            job_ids.append(job_id)

        # First job in the class takes the cold-worker overhead
        # (scrape + download + extract). Remaining jobs finish quickly
        # against a warm worker, so a generous shared deadline works.
        for job_id in job_ids:
            job_url = f"{self.base_url}/api/jobs/{job_id}/"
            result = poll_for_completion(
                self.session, job_url, timeout=1200,
            )
            assert result["status"] == "DONE", (
                f"Job {job_id} did not complete. "
                f"Status: {result['status']}, "
                f"Error: {result.get('error_message', 'N/A')}"
            )

    def test_blender_comes_from_the_cache_not_a_download(self):
        """#388: a class started with the e2e Blender cache warm downloads no Blender.

        Stands alone: a worker waiting for approval gets no required Blender
        versions (#496), so it installs Blender at its first heartbeat after
        the harness accepts it. This waits for its download line, then checks
        that the manager took the seeded build without a download and the
        worker got it from the manager, not online.
        """
        if not self.blender_seeded:
            pytest.skip("the e2e Blender cache was empty when this class started (a cold first class)")
        worker_out = blender_cache.wait_for_worker_fetch(lambda: "\n".join(peek_log_files(self.worker_proc)))
        manager_log = blender_cache.manager_log(self.manager_env)
        assert blender_cache.REUSED_LINE in manager_log
        assert not blender_cache.ONLINE_LINE.search(manager_log), "the manager downloaded Blender"
        assert blender_cache.FROM_MANAGER_LINE in worker_out
        assert not blender_cache.ONLINE_LINE.search(worker_out), "the worker downloaded Blender online"

    def test_paused_job_exclusion(self):
        """A paused job should not be claimed by the worker."""
        # The job is created QUEUED and can only be paused by a second
        # request, so the live worker could claim it in between (#267).
        # While the global queue is paused, worker polls return nothing:
        # create and pause the job then, and resume the queue after.
        self._set_queue_paused(True)
        try:
            paused_job_id = self._submit_job("paused")
            resp = self.session.post(
                f"{self.base_url}/api/jobs/{paused_job_id}/pause/",
                timeout=30,
            )
            assert resp.status_code == 200, (
                f"Pause failed: {resp.status_code} {resp.text}"
            )
        finally:
            self._set_queue_paused(False)

        # With the queue running again, the job itself is paused:
        # wait and verify the job stays QUEUED (not claimed).
        time.sleep(15)
        resp = self.session.get(
            f"{self.base_url}/api/jobs/{paused_job_id}/", timeout=30,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "QUEUED", (
            f"Paused job should remain QUEUED, "
            f"got: {resp.json()['status']}"
        )
        assert resp.json()["is_paused"] is True
        assert resp.json()["assigned_worker"] is None

        # Unpause and verify the job gets picked up.
        resp = self.session.post(
            f"{self.base_url}/api/jobs/{paused_job_id}/unpause/",
            timeout=30,
        )
        assert resp.status_code == 200

        # 900s covers the case where this test runs first under
        # pytest -k and has to absorb the cold-worker overhead.
        job_url = f"{self.base_url}/api/jobs/{paused_job_id}/"
        result = poll_for_completion(
            self.session, job_url, timeout=900,
        )
        assert result["status"] == "DONE", (
            f"Job should complete after unpausing. "
            f"Status: {result['status']}"
        )
