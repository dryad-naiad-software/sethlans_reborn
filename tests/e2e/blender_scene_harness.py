# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Harness of the Blender scenes e2e tests (spec chunk 5, tests 28 and 29).

On top of ``CoreWorkflowsHarness`` (manager, worker, project), the class
waits for the worker's Blender, builds the textured scene with it
(``blender_scene_build.py``), zips ``scene.blend`` with
``textures/red.png`` and uploads the zip as a scene asset.

``first_render()`` renders that scene once per class with the payload the
job form sends for an unchanged scene (SC-FM-3), so test 28 and test 29 each
run on their own and in either order. The worker's cache entry of the
scene is found by its pin under the worker's data folder.
"""

import re
import stat
import subprocess
import time
import zipfile
from pathlib import Path

from PIL import Image

from sethlans_worker_agent.platform_utils import get_executable_path_for_blender
from tests.e2e.core_workflows_harness import CoreWorkflowsHarness
from tests.e2e.helpers import poll_for_completion
from tests.e2e.scratch_home import worker_identity_dir

BUILD_SCRIPT = Path(__file__).resolve().parent / "blender_scene_build.py"
BLENDER_WAIT_S = 1200  # a cold worker gets Blender from the manager, which fetches it first
BUILD_TIMEOUT_S = 300
RENDER_TIMEOUT_S = 600
# The worker's "<label> <key16> cached" line, written once per download and publish (populate.py).
CACHED_LINE = "Scene cache entry {key16} cached"
WRITE_BITS = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH


def wait_for_worker_blender(session, base_url, worker_data_dir, timeout=BLENDER_WAIT_S):
    """The executable of the first Blender the worker reports in ``available_tools``."""
    deadline = time.monotonic() + timeout
    versions = []
    while not versions:
        if time.monotonic() >= deadline:
            raise AssertionError(f"the worker reported no installed Blender within {timeout} s")
        resp = session.get(f"{base_url}/api/heartbeat/", timeout=30)
        resp.raise_for_status()
        versions = [v for w in resp.json() for v in (w.get("available_tools") or {}).get("blender", [])]
        if not versions:
            time.sleep(3)
    tools = worker_identity_dir(worker_data_dir) / "tools" / "blender"
    installs = sorted(tools.glob(f"blender-{versions[0]}-*"))
    assert len(installs) == 1, f"expected one install of Blender {versions[0]} in {tools}: {installs}"
    exe = Path(get_executable_path_for_blender(tools, installs[0].name))
    assert exe.is_file(), f"no Blender executable at {exe}"
    return exe


def build_textured_zip(blender_exe, work_dir):
    """Build ``scene.blend`` beside ``textures/red.png`` with Blender and zip both; returns the zip path."""
    out = Path(work_dir) / "scene"
    (out / "textures").mkdir(parents=True)
    Image.new("RGB", (16, 16), (255, 0, 0)).save(out / "textures" / "red.png")
    cmd = [str(blender_exe), "--background", "--factory-startup", "--python-exit-code", "1",
           "--python", str(BUILD_SCRIPT), "--", str(out)]
    run = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=BUILD_TIMEOUT_S)
    assert run.returncode == 0 and "SCENE BUILT:" in run.stdout, (
        f"Blender could not build the scene (exit {run.returncode}):\n{run.stdout[-4000:]}\n{run.stderr[-4000:]}")
    archive = Path(work_dir) / "textured.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(out / "scene.blend", "scene.blend")
        zf.write(out / "textures" / "red.png", "textures/red.png")
    return archive


def form_payload(name, asset_id, info):
    """The single-job payload the form sends for an unchanged scene (``buildSingleJobPayload``, SC-FM-3).

    Only the output-format key in ``render_settings``; the job fields; the
    scene's frame, engine and feature set (``SCENE``); CPU.
    """
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return {
        "name": name, "asset_id": asset_id,
        "output_file_pattern": f"//render/{slug}_####.png",
        "start_frame": info["frame_current"], "end_frame": info["frame_current"],
        "render_engine": info["engine_choice"], "render_device": "CPU",
        "cycles_feature_set": "SCENE",
        "render_settings": {"render.image_settings.file_format": "PNG"},
    }


def tree_files(entry_dir):
    """``{relative path: (inode, mtime_ns, size, writable)}`` of every file under ``<entry>/tree``."""
    tree = Path(entry_dir) / "tree"
    files = {}
    for path in sorted(p for p in tree.rglob("*") if p.is_file()):
        st = path.stat()
        files[path.relative_to(tree).as_posix()] = (
            st.st_ino, st.st_mtime_ns, st.st_size, bool(stat.S_IMODE(st.st_mode) & WRITE_BITS))
    return files


class BlenderSceneHarness(CoreWorkflowsHarness):
    """Manager + worker, and the textured zip scene uploaded as an asset."""

    @classmethod
    def setup_class(cls):
        super().setup_class()
        try:
            blender = wait_for_worker_blender(cls.session, cls.base_url, cls.worker_data_dir)
            cls.zip_path = build_textured_zip(blender, cls.temp_dir / "scene_build")
            cls.zip_asset_id = cls._upload_asset("textured.zip", cls.zip_path)
            cls.zip_asset = cls.get_json(f"/api/assets/{cls.zip_asset_id}/")
        except BaseException:
            cls.teardown_class()
            raise
        cls.first = None
        cls.first_entry = None

    @classmethod
    def get_json(cls, path):
        resp = cls.session.get(f"{cls.base_url}{path}", timeout=30)
        assert resp.status_code == 200, f"GET {path}: {resp.status_code} {resp.text}"
        return resp.json()

    @classmethod
    def render_unchanged(cls, name):
        """Submit the form's unchanged-scene payload and return the job once it is DONE."""
        payload = form_payload(name, cls.zip_asset_id, cls.zip_asset["scene_info"])
        resp = cls.session.post(f"{cls.base_url}/api/jobs/", json=payload, timeout=30)
        assert resp.status_code == 201, f"Job creation failed: {resp.status_code} {resp.text}"
        job = poll_for_completion(cls.session, f"{cls.base_url}/api/jobs/{resp.json()['id']}/",
                                  timeout=RENDER_TIMEOUT_S)
        assert job["status"] == "DONE", f"Job {job['id']}: {job['status']} {job.get('error_message')}"
        return job

    @classmethod
    def first_render(cls):
        """The class's first DONE job of the zip scene, and its cache entry's files right after it."""
        if cls.first is None:
            job = cls.render_unchanged("E2E Textured Zip")
            cls.first_entry = tree_files(cls.entry_dir())
            cls.first = job
        return cls.first

    @classmethod
    def entry_dir(cls):
        """The worker's cache entry of the zip scene: ``<worker data>/scenes/p/<key16>``."""
        return worker_identity_dir(cls.worker_data_dir) / "scenes" / "p" / cls.zip_asset["scene_sha256"][:16]

    @classmethod
    def cached_lines(cls):
        """How many times the worker logged that it downloaded and published the zip scene."""
        logs = worker_identity_dir(cls.worker_data_dir) / "logs"
        line = CACHED_LINE.format(key16=cls.zip_asset["scene_sha256"][:16])
        return sum(path.read_text(encoding="utf-8", errors="replace").count(line)
                   for path in sorted(logs.glob("worker.log*")))

    @classmethod
    def download_output(cls, job):
        """The job's rendered image as a PIL image."""
        url = job["output_file"]
        resp = cls.session.get(url if url.startswith("http") else f"{cls.base_url}{url}", timeout=60)
        assert resp.status_code == 200, f"output download: HTTP {resp.status_code}"
        path = cls.temp_dir / f"output_{job['id']}.png"
        path.write_bytes(resp.content)
        with Image.open(path) as img:
            return img.convert("RGB")
