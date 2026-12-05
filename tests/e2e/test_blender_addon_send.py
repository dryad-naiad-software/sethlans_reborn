# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
E2E test of the Blender add-on: send a scene from Blender to the farm (add-on spec test 23).

A real manager behind Caddy, a real worker and Blender, CPU only. The
add-on zip is downloaded from the manager (``GET /api/blender-addon/``) and
installed into a scratch Blender user folder of the worker's own Blender
(the same build that renders the frames). A pairing code is made through
the admin session. ``tests/blender_addon/in_blender/drive_send.py`` then
runs in that Blender (``--background --factory-startup --online-mode``)
on a scratch copy of ``packable.blend`` and presses the add-on's buttons:
Connect, It matches, connect, Send to farm (a 2-frame animation, new
project, PNG). Background mode reports ``bpy.data.is_dirty`` as always
true, so the driver sets only that fact to false while Send to farm reads
the scene (see the driver). It drives each task on the main thread, since
timers do not run in background mode.
"""

import hashlib
import io
import json
import shutil
import ssl
import zipfile
from pathlib import Path

from PIL import Image

from tests.e2e.blender_scene_harness import wait_for_worker_blender
from tests.e2e.core_workflows_harness import CoreWorkflowsHarness
from tests.e2e.helpers import poll_for_completion
from tests.e2e.process_manager import REPO_ROOT, manager_cert_path
from tools.blender_addon_probe import blender_run

FIXTURES = REPO_ROOT / "tests" / "assets" / "blender_addon"
DRIVER = REPO_ROOT / "tests" / "blender_addon" / "in_blender" / "drive_send.py"
INSTALL_TIMEOUT_S = 300
DRIVER_TIMEOUT_S = 900  # the driver's own deadlines end it first (send: 600 s)
RENDER_TIMEOUT_S = 900
PROJECT_NAME = "Addon Send E2E"
JOB_NAME = "Addon Send"
SAMPLE_KEYS = ("cycles.samples", "eevee.taa_render_samples")
RESOLUTION_KEYS = ("render.resolution_x", "render.resolution_y", "render.resolution_percentage")
FIXTURE_SIZE = (32, 32)  # packable.blend renders 32 x 32 (its README)
FRAME_NAMES = ["frame_0001.png", "frame_0002.png"]


def cert_fingerprint(cert_path):
    """Lower-case hex SHA-256 of the certificate's DER bytes (the manager's own format)."""
    der = ssl.PEM_cert_to_DER_cert(Path(cert_path).read_text(encoding="ascii"))
    return hashlib.sha256(der).hexdigest()


def copy_packable(dest):
    """A scratch copy of ``packable.blend`` and its external ``tex/red.png``; the copy's path."""
    (dest / "tex").mkdir(parents=True)
    shutil.copyfile(FIXTURES / "tex" / "red.png", dest / "tex" / "red.png")
    shutil.copyfile(FIXTURES / "packable.blend", dest / "packable.blend")
    return dest / "packable.blend"


class TestBlenderAddonSend(CoreWorkflowsHarness):
    """The add-on pairs with the manager and sends ``packable.blend``; the worker renders it."""

    @classmethod
    def setup_class(cls):
        super().setup_class()
        try:
            cls.blender = wait_for_worker_blender(cls.session, cls.base_url, cls.worker_data_dir)
            cls.blender_env = blender_run.addon_env(cls.temp_dir / "addon_blender")
        except BaseException:
            cls.teardown_class()
            raise

    def _post(self, path, body):
        resp = self.session.post(f"{self.base_url}{path}", json=body, timeout=30)
        assert resp.status_code == 201, f"POST {path}: {resp.status_code} {resp.text}"
        return resp.json()

    def _get(self, path):
        resp = self.session.get(f"{self.base_url}{path}", timeout=60)
        assert resp.status_code == 200, f"GET {path}: {resp.status_code} {resp.text[:500]}"
        return resp

    def _install_addon(self):
        """Download the add-on zip from the manager and install it into the scratch Blender user folder."""
        zip_path = self.temp_dir / "sethlans.zip"
        zip_path.write_bytes(self._get("/api/blender-addon/").content)
        run = blender_run.run(self.blender, ["--background", "--factory-startup", "--command", "extension",
                                             "install-file", "-r", "user_default", "-e", zip_path],
                              self.blender_env, timeout=INSTALL_TIMEOUT_S)
        assert run["exit"] == 0, f"extension install-file failed:\n{run['output'][-3000:]}"

    def _run_driver(self, code, fingerprint, blend):
        """Run ``drive_send.py`` in the add-on's Blender; its ``result.json``."""
        given = {"url": self.base_url, "code": code, "fingerprint": fingerprint,
                 "project_name": PROJECT_NAME, "job_name": JOB_NAME}
        input_path, result_path = self.temp_dir / "drive_input.json", self.temp_dir / "drive_result.json"
        input_path.write_text(json.dumps(given), encoding="utf-8")
        args = ["--background", "--factory-startup", "--online-mode", blend, "--python-exit-code", "3",
                "--python", DRIVER, "--", input_path, result_path]
        run = blender_run.run(self.blender, args, self.blender_env, timeout=DRIVER_TIMEOUT_S)
        result = blender_run.read_json(result_path, run)
        assert run["exit"] == 0 and "error" not in result, (
            f"the add-on's send failed (exit {run['exit']}):\n{json.dumps(result, indent=1)}\n{run['output'][-4000:]}")
        return result

    def _frames(self, animation_id):
        """``{frame file name: RGB image}`` of the animation's frames zip: frames 1 and 2, each a PNG."""
        resp = self._get(f"/api/animations/{animation_id}/download/")
        frames = {}
        with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
            assert sorted(archive.namelist()) == FRAME_NAMES, archive.namelist()
            for name in FRAME_NAMES:
                with Image.open(io.BytesIO(archive.read(name))) as img:
                    assert img.format == "PNG", f"{name} is {img.format}, not PNG"
                    frames[name] = img.convert("RGB")
        return frames

    def test_send_animation_from_blender(self):
        """Add-on spec test 23 (BA-NET-5, BA-PK-1, BA-UP-1, BA-UP-4): Blender sends a packed animation the farm renders.

        The admin session makes a code; the add-on fetches the manager's
        fingerprint (the certificate's SHA-256, as the code's answer shows),
        redeems the code over the pinned connection, reads the scene's facts
        (``tex/red.png`` is an external file to pack), packs a copy in the
        child Blender, creates a new project, uploads the copy and creates a
        2-frame animation. The worker renders frames 1 and 2 as PNG at the
        scene's own 32 x 32, and the centre pixel is the texture's red, so
        the packed texture arrived. The animation and its jobs name PNG and
        carry no samples or resolution keys. The file on disk is unchanged.
        """
        self._install_addon()
        pairing = self._post("/api/client-pairing/", {"client_kind": "blender"})
        fingerprint = cert_fingerprint(manager_cert_path(self.manager_env))
        assert pairing["cert_fingerprint"] == fingerprint, pairing
        blend = copy_packable(self.temp_dir / "scene")
        original = blend.read_bytes()

        result = self._run_driver(pairing["code"], fingerprint, blend)
        # Background mode reports the file as changed even right after a save; the driver's bypass of
        # PF-E4 rests on that. If a later Blender reports False here, the bypass can go.
        assert result["read_is_dirty"] is True, result
        facts = result["facts"]
        assert (facts["engine"], facts["file_format"], facts["frames"]) == ("CYCLES", "PNG", [1, 2]), facts
        assert (facts["missing_files"], facts["unpackable"]) == ([], []), facts
        assert [Path(p).name for p in facts["packable_files"]] == ["red.png"], facts
        assert result["fingerprint"] == fingerprint and result["connected"].startswith("Connected to "), result
        sent = result["sent"]
        assert sent and sent["kind"] == "animation", result  # set only when the send ends in "done"
        # BA-UP-1: the project the send created is now the panel's chosen existing project.
        assert (result["project_mode"], result["project_id"]) == ("EXISTING", sent["project_id"]), result
        assert blend.read_bytes() == original, "the send changed the file on disk"

        project = self._get(f"/api/projects/{sent['project_id']}/").json()
        assert (project["name"], project["renderer"]) == (PROJECT_NAME, "BLENDER"), project
        animation = poll_for_completion(self.session, f"{self.base_url}/api/animations/{sent['job_id']}/",
                                        timeout=RENDER_TIMEOUT_S)
        assert animation["status"] == "DONE", f"animation {animation['id']}: {animation['status']}"
        assert str(animation["project"]) == sent["project_id"], animation
        assert animation["total_frames"] == animation["completed_frames"] == 2, animation
        jobs = self._get(f"/api/jobs/?animation={animation['id']}").json()
        assert sorted(job["start_frame"] for job in jobs) == [1, 2], jobs
        for settings in [animation["render_settings"]] + [job["render_settings"] for job in jobs]:
            assert settings.get("render.image_settings.file_format") == "PNG", settings
            assert not set(settings) & {*SAMPLE_KEYS, *RESOLUTION_KEYS}, settings

        frames = self._frames(animation["id"])
        for name, image in frames.items():
            assert image.size == FIXTURE_SIZE, (name, image.size)
            r, g, b = image.getpixel((image.width // 2, image.height // 2))
            assert r >= 200 and g <= 60 and b <= 60, f"{name}: centre pixel {(r, g, b)} is not the texture's red"
