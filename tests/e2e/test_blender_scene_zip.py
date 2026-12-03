# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
E2E tests of Blender zip scenes (Blender scenes spec, chunk 5: tests 28 and 29).

A real manager, worker and Blender (CPU). The worker's Blender builds a
scene whose plane is textured from ``//textures/red.png``; the zip of
``scene.blend`` and ``textures/red.png`` is uploaded as a scene asset and
rendered with the payload the job form sends for an unchanged scene. The
harness is in ``tests/e2e/blender_scene_harness.py``.
"""

from tests.e2e.blender_scene_harness import BlenderSceneHarness, tree_files

SAMPLE_KEYS = ("cycles.samples", "eevee.taa_render_samples")
RESOLUTION_KEYS = ("render.resolution_x", "render.resolution_y", "render.resolution_percentage")


class TestBlenderSceneZip(BlenderSceneHarness):
    """A zip scene with an external texture, rendered unchanged, and the worker's scene cache."""

    def test_textured_zip_renders_unchanged(self):
        """Spec test 28, AC-1 and AC-2 (SC-UP, SC-RD, SC-WK-3, SC-FM-3): a textured zip scene renders with its texture.

        The upload is read as a ready zip scene with the texture found and
        AC-2's values (Cycles 4096 samples, 3840x2160 at 50 %, frames
        0-120). Submitted as the form sends an unchanged scene, the job
        stores no samples or resolution keys (nor a feature set), and the
        frame renders at the scene's resolution times its scale, 1920x1080,
        with the texture's red at the centre, not missing-texture magenta.
        """
        asset = self.zip_asset
        assert (asset["scene_kind"], asset["scene_status"], asset["blend_path"]) == ("zip", "ready", "scene.blend"), asset
        info = asset["scene_info"]
        assert (info["engine_choice"], info["cycles_samples"]) == ("CYCLES", 4096), info
        assert (info["resolution_x"], info["resolution_y"], info["resolution_percentage"]) == (3840, 2160, 50), info
        assert (info["frame_start"], info["frame_end"], info["frame_current"]) == (0, 120, 0), info
        assert (info["external_files"], info["missing_files"]) == (1, []), info

        job = self.first_render()
        sent = set(job["render_settings"])
        assert not sent & {*SAMPLE_KEYS, *RESOLUTION_KEYS, "cycles.feature_set"}, job["render_settings"]
        assert job["cycles_feature_set"] == "SCENE", job

        image = self.download_output(job)
        pct = info["resolution_percentage"]
        expected = (info["resolution_x"] * pct // 100, info["resolution_y"] * pct // 100)
        assert image.size == expected == (1920, 1080), image.size
        r, g, b = image.getpixel((image.width // 2, image.height // 2))
        assert r >= 200 and g <= 60 and b <= 60, f"centre pixel {(r, g, b)} is not the texture's red"

    def test_second_job_reuses_cached_scene(self):
        """Spec test 29 (SC-WK-3): a second job of the same scene on the same worker downloads nothing.

        The manager keeps no access log, so the download is counted on the
        worker: it logs "Scene cache entry <key16> cached" once per download
        and publish. After the second job that line is still there once, and
        the cache entry's files are the same files (inode, time, size) as
        after the first job. Every cached file is read-only.
        """
        first = self.first_render()
        assert self.cached_lines() == 1, "the first job did not download the scene exactly once"
        second = self.render_unchanged("E2E Textured Zip Again")
        assert second["assigned_worker"] == first["assigned_worker"], (first, second)

        assert self.cached_lines() == 1, "the second job downloaded the scene again"
        entry = tree_files(self.entry_dir())
        assert entry == self.first_entry, f"the cache entry changed:\n{self.first_entry}\n{entry}"
        assert set(entry) == {"scene.blend", "textures/red.png"}, entry
        writable = [path for path, (_ino, _mtime, _size, can_write) in entry.items() if can_write]
        assert not writable, f"cached files are writable: {writable}"
