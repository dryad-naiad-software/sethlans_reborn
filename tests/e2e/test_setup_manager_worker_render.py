# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A manager and worker set up from a clean machine through the launcher, a CPU frame, Reset
setup, and a second frame.

The launcher loop runs from source (``setup_harness``) with the manager's Blender cache runner
on and the session Blender cache, so a warm run downloads nothing.
This render test runs on Linux only (cloud Ubuntu in CI, where ``pytest tests/e2e`` runs it
with the setup-only tests); the setup-only tests run on every OS. ``SETHLANS_E2E_SETUP_RENDER=1``
runs it on another OS by hand. About 2-4 min warm; a cold Blender cache adds the download.
"""
import os
import sys

import pytest

from shared import owner_only_acl
from tests._farm_state import enrolled_workers
from tests.e2e.core_workflows_harness import FAST_RENDER_SETTINGS, TEST_SCENE
from tests.e2e.helpers import poll_for_completion, verify_image_output
from tests.e2e.setup_harness import TIMEOUT_S, SetupRun, answers_of, make_data_root
from tests.e2e.worker_process import wait_for_worker
from tests.integration.manager.setup_mode.caddy_front import caddy_binary_or_skip

RENDER_HERE = sys.platform.startswith("linux") or os.environ.get("SETHLANS_E2E_SETUP_RENDER") == "1"

# The worker is accepted at once, so there is no window to seed: it runs the real benchmark before its first
# claim (BM-20; CPU at most 3 min plus about 1 min per card, BM-8; room for three cards).
BENCHMARK_S = 3 * 60 + 3 * 60
FRAME_S = 900 + BENCHMARK_S  # a cold worker fetches Blender first, then benchmarks
WORKER_S = 180

pytestmark = [
    pytest.mark.timeout(TIMEOUT_S * 2 + BENCHMARK_S, method="thread"),
    pytest.mark.skipif(not RENDER_HERE, reason="the setup render e2e runs on Linux only"
                                               "; SETHLANS_E2E_SETUP_RENDER=1 runs it here"),
]


@pytest.fixture
def render_run(tmp_path, monkeypatch):
    """A render :class:`SetupRun`; at teardown it stops, then its Blender builds go to the session cache."""
    caddy_binary_or_skip()
    for data_root in make_data_root(tmp_path):
        run = SetupRun(tmp_path, monkeypatch, data_root, blender=True)
        try:
            yield run
        finally:
            try:
                run.stop()
            finally:
                run.save_blender()


def _render(run, session, asset_id, name) -> dict:
    resp = session.post(f"{run.base_url}/api/jobs/", json={
        "name": name, "asset_id": asset_id, "output_file_pattern": f"renders/{name}_####.png",
        "start_frame": 1, "end_frame": 1, "render_engine": "CYCLES", "render_device": "CPU",
        "render_settings": FAST_RENDER_SETTINGS,
    }, timeout=30)
    assert resp.status_code == 201, resp.text
    job = poll_for_completion(session, f"{run.base_url}/api/jobs/{resp.json()['id']}/", timeout=FRAME_S)
    assert job["status"] == "DONE", job
    verify_image_output(session, job["output_file"], run.base_url)
    return job


def _project_with_scene(run, session) -> tuple:
    resp = session.post(f"{run.base_url}/api/projects/", json={"name": "Setup E2E"}, timeout=30)
    assert resp.status_code == 201, resp.text
    project = resp.json()["id"]
    with open(TEST_SCENE, "rb") as handle:
        resp = session.post(f"{run.base_url}/api/assets/", data={"name": "test_scene.blend", "project": project},
                            files={"blend_file": ("test_scene.blend", handle, "application/octet-stream")},
                            timeout=60)
    assert resp.status_code == 201, resp.text
    return project, resp.json()["id"]


def _assert_data_layout(run) -> None:
    """AC-8: the data folder holds the manager's database and media and the worker's tools and
    scene cache (Blender scenes SC-WK-1; the old ``assets`` folder is gone, SC-WK-8), root,
    ``manager`` and ``worker`` owner-only; the settings folder holds the identity."""
    data, settings = run.data_root, run.settings_dir
    for path in (data / "manager" / "db.sqlite3", settings / "sethlans.ini", settings / "worker" / "config.json",
                 settings / "manager" / "secret_key"):
        assert path.is_file(), path
    for path in (data / "manager" / "media", data / "worker" / "tools", data / "worker" / "scenes"):
        assert path.is_dir(), path
    assert not os.path.lexists(data / "worker" / "assets"), "the old worker asset folder is still there"
    for path in (data, data / "manager", data / "worker"):
        assert owner_only_acl.verify_owner_only(path), path


def _reset_form(run) -> dict:
    """AC-9: Reset opens setup again; the form is pre-filled, holds no secret and keeps the
    admin accounts and the enrollment."""
    run.request_reset()
    run.wait_state("SETUP", 120)
    client = run.setup_client()
    resp = client.call("GET", "/api/setup/form/")
    assert resp.status == 200, resp.raw
    form = resp.json()
    assert form["mode"] == "manager_worker" and form["data_folder"]["path"] == str(run.data_root), form
    assert form["admin"]["keep_existing"] is True and form["admin"]["password"] == ""
    assert form["manager"]["keep_enrollment"] is True and form["manager"]["enrollment_key"] == ""
    assert not form["worker"].get("ui_password") and form["database"]["password"] == ""
    return form


def test_render_then_reset_keeps_everything_and_renders_again(render_run):
    """AC-8, AC-9 (manager and worker): after setup a CPU frame renders and the data
    folder has the layout the setup form names; Reset setup with the form submitted unchanged keeps the project,
    its output, the admin login and the worker's enrollment (same token, one worker), and the
    worker renders a second frame without enrolling again."""
    render_run.extra_logs.append(lambda: enrolled_workers(render_run.cache_env()["SETHLANS_DB_NAME"]))  # #669
    run = render_run.start()
    run.wait_state("SETUP", 60)
    resp = run.submit(run.manager_answers("manager_worker"))
    assert resp.status == 200, resp.raw
    # The submit's 200 comes before setup mode exits; the manager then starts, migrates a new
    # database and only then runs the cache runner's first sweep, so the sweep marker is in
    # place seconds before it. The seed waits for that sweep and is done before the worker,
    # started once the manager answers, registers (``blender_cache`` module doc).
    run.prepare_blender()
    run.seed_blender()
    run.wait_state("RUNNING")
    session = run.session()
    with run.explained():  # #669
        worker = wait_for_worker(session, run.base_url, timeout=WORKER_S)
    project, asset = _project_with_scene(run, session)
    first = _render(run, session, asset, "first")
    _assert_data_layout(run)
    token = run.worker_config()["manager"]["api_token"]

    form = _reset_form(run)
    resp = run.setup_client().submit(answers_of(form))
    assert resp.status == 200, resp.raw
    run.wait_state("RUNNING")

    session = run.session()
    assert [p["id"] for p in session.get(f"{run.base_url}/api/projects/", timeout=30).json()] == [project]
    verify_image_output(session, first["output_file"], run.base_url)
    second = _render(run, session, asset, "second")
    assert second["assigned_worker"] == first["assigned_worker"] == worker["id"]
    assert run.worker_config()["manager"]["api_token"] == token
    workers = session.get(f"{run.base_url}/api/heartbeat/", timeout=30).json()
    assert [w["id"] for w in workers] == [worker["id"]]
