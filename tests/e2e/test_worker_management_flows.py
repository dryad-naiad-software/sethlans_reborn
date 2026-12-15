# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
E2E: Disable and Remove of a worker that is rendering (worker management AC-2, AC-3).

Real processes: the manager (Waitress + Caddy), worker agents and Blender
(CPU, the smallest test scene, 1024 samples so the render is still running
when the admin acts). Every wait polls with a deadline.

* AC-2 (WM-ADM-2, WM-ADM-3): Disable a worker mid-render. Its Blender stops
  within the render watcher's interval, the job leaves it at once, a second
  worker finishes it, the disabled state survives a manager restart, and
  Enable lets the first worker claim again.
* AC-3 (WM-ADM-5, WM-PA-4): Remove a worker mid-render. Its Blender stops,
  the job goes back to the queue and the worker page says "Not enrolled".
"""

import logging

import pytest

from tests.e2e.benchmark_seed import assert_seed_untouched
from tests.e2e.helpers import verify_image_output
from tests.e2e.worker_mgmt_harness import QUICK_RENDER_SETTINGS, WorkerMgmtHarness
from tests.e2e.worker_stop_harness import JobWatcher

logger = logging.getLogger(__name__)

SETUP_TIMEOUT = 1500  # two cold workers get Blender from the manager, which fetches it first
RENDER_TIMEOUT = 600
# The render watcher checks the manager every 2 s (blender_run._watch) and a stopped Blender has
# up to 10 s to exit (blender_stop.STOP_WAIT_SECONDS); one more request round trip on top.
STOP_WITHIN_SECONDS = 20
FINISHED = ("DONE", "ERROR", "CANCELED")


def _finished(watcher, what):
    job = watcher.wait_for(lambda j: j["status"] in FINISHED, RENDER_TIMEOUT, what)
    assert job["status"] == "DONE", f"Job did not render: {job}"
    assert job["output_file"], f"DONE without an output file: {job}"
    return job


@pytest.mark.timeout(2400)
class TestDisableMidRender(WorkerMgmtHarness):
    """AC-2: a disabled worker stops, another takes the job, Enable restores claiming."""

    def test_disable_stops_render_second_worker_finishes_enable_claims_again(self):
        self.assert_scratch(self.worker_env)
        self.assert_scratch(self.manager_env)
        self.start_second_worker()
        self.accept_second_worker()
        assert len(self.wait_for_accepted_workers(2, SETUP_TIMEOUT)) == 2

        job_id = self.submit_job("disable_flow")
        watcher = JobWatcher(self.session, self.base_url, job_id)
        renders = self.wait_for_render(watcher, "disable_flow_####", RENDER_TIMEOUT, cpu_seconds=10)
        first_id = watcher.last["assigned_worker"]
        first = self.row_by_id(first_id)
        second = next(w for w in self.worker_rows() if w["id"] != first_id)

        # Disable: the job leaves the first worker at once, uncounted, and its render stops.
        self.worker_action(first, "disable")
        job = watcher.poll()
        assert job["assigned_worker"] != first_id, f"Still assigned to the disabled worker: {job}"
        stopped_after = self.wait_until_gone(renders, STOP_WITHIN_SECONDS)
        logger.info("Blender of the disabled worker ended %.1fs after Disable", stopped_after)

        # The second worker takes the job and finishes it.
        job = _finished(watcher, "the second worker to finish the job")
        assert job["assigned_worker"] == second["id"]
        verify_image_output(self.session, job["output_file"], self.base_url)
        assert self.requeue_counts(job_id) == (0, 0)
        assert {"CANCELED", "ERROR"}.isdisjoint(watcher.statuses()), watcher.history

        # The disabled state is in the database: it survives a manager restart.
        self.restart_manager()
        assert self.row_by_id(first_id)["disabled"] is True
        assert self.row_by_id(second["id"])["disabled"] is False

        # Enable lets the first worker claim again (the second is disabled so only it can).
        self.worker_action(second, "disable")
        self.worker_action(first, "enable")
        quick = JobWatcher(self.session, self.base_url,
                           self.submit_job("enable_flow", settings=QUICK_RENDER_SETTINGS))
        job = _finished(quick, "the re-enabled worker to render")
        assert job["assigned_worker"] == first_id
        self.assert_second_seed_untouched()


@pytest.mark.timeout(1800)
class TestRemoveMidRender(WorkerMgmtHarness):
    """AC-3: a removed worker stops rendering and reports "Not enrolled"."""

    seed_check_after = False  # Remove deletes the seeded worker and, by design, its benchmark rows

    def test_remove_stops_render_and_worker_is_not_enrolled(self):
        self.assert_scratch(self.worker_env)
        self.assert_scratch(self.manager_env)
        self.wait_for_accepted_workers(1, SETUP_TIMEOUT)
        job_id = self.submit_job("remove_flow")
        watcher = JobWatcher(self.session, self.base_url, job_id)
        renders = self.wait_for_render(watcher, "remove_flow_####", SETUP_TIMEOUT, cpu_seconds=10)
        row = self.row_by_id(watcher.last["assigned_worker"])
        assert_seed_untouched(self.db_path, self.seeded_worker_id)  # BM-20: no benchmark of its own so far

        self.remove_worker(row)
        job = watcher.poll()
        assert job["status"] == "QUEUED" and job["assigned_worker"] is None, job
        stopped_after = self.wait_until_gone(renders, STOP_WITHIN_SECONDS)
        logger.info("Blender of the removed worker ended %.1fs after Remove", stopped_after)

        assert self.row_by_id(row["id"]) is None
        watcher.wait_for(lambda _j: self.manager_state(self.ui_upstream_port) == "not_enrolled",
                         60, "the worker page to say Not enrolled")
        assert self.worker_proc.poll() is None, "The worker process ended instead of staying up not enrolled"
        assert watcher.poll()["status"] == "QUEUED"
