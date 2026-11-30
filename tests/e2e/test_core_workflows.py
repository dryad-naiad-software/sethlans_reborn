# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
E2E tests for core rendering workflows.

Tests the full pipeline: project creation, asset upload, job submission,
worker claiming, rendering, output upload, and image verification.
Covers single-frame CPU render, animation render (with its videos and
frames zip), and tiled render.

The class-scoped manager + worker harness (boot, asset upload, teardown,
log dumps) lives in ``tests/e2e/core_workflows_harness.py``.
"""

import zipfile

import pytest

from tests.e2e import tiled_render_checks as checks
from tests.e2e import unreal_sequence_media as media
from tests.e2e.core_workflows_harness import (
    ANIMATION_BLEND,
    FAST_RENDER_SETTINGS,
    CoreWorkflowsHarness,
)
from tests.e2e.helpers import (
    poll_for_completion,
    verify_image_output,
)

NTSC = (24000, 1001)


class TestCoreWorkflows(CoreWorkflowsHarness):
    """Tests for the core rendering pipeline."""

    def test_single_frame_cpu_render(self):
        """Submit a single-frame CPU job and verify rendered output."""
        resp = self.session.post(
            f"{self.base_url}/api/jobs/",
            json={
                "name": "E2E Single Frame CPU",
                "asset_id": self.scene_asset_id,
                "output_file_pattern": "renders/single_####.png",
                "start_frame": 1,
                "end_frame": 1,
                "render_engine": "CYCLES",
                "render_device": "CPU",
                "render_settings": FAST_RENDER_SETTINGS,
            },
            timeout=30,
        )
        assert resp.status_code == 201, (
            f"Job creation failed: {resp.status_code} {resp.text}"
        )
        job_id = resp.json()["id"]
        job_url = f"{self.base_url}/api/jobs/{job_id}/"

        # First test in the class — absorbs cold-worker overhead
        # (blender.org scrape + download + extract). Subsequent tests
        # reuse the cached Blender and can keep tighter budgets.
        result = poll_for_completion(self.session, job_url, timeout=900)
        assert result["status"] == "DONE", (
            f"Job did not complete successfully. Status: {result['status']}, "
            f"Error: {result.get('error_message', 'N/A')}"
        )

        output_file = result.get("output_file")
        assert output_file, "Job completed but has no output_file"
        verify_image_output(self.session, output_file, self.base_url)

    @pytest.mark.skipif(
        not ANIMATION_BLEND.exists(),
        reason="animation.blend not found in tests/assets/",
    )
    def test_animation_render(self, tmp_path):
        """Video-output spec test 20, AC-5 (VO-VID-4, VO-VID-5, VO-RATE-3, VO-ZIP-1): an animation and its videos.

        Three CPU frames with a first video at ``[24000, 1001]``; once the
        animation is DONE a second video at 30 is made with
        ``POST /api/animation-videos/``. Both videos reach DONE as records of
        their own and the first is unchanged by the second. Each download
        holds 3 frames at its own rate, read with the manager's FFmpeg as a
        ``framecrc`` list; the frames zip holds the 3 frames.
        """
        assert self.animation_asset_id, "Animation asset not uploaded"
        ffmpeg = media.wait_for_ffmpeg(self.session, self.base_url)
        anim_id = self._post("/api/animations/", {
            "name": "E2E Animation", "project": self.project_id, "asset_id": self.animation_asset_id,
            "output_file_pattern": "renders/anim_####.png", "start_frame": 1, "end_frame": 3, "frame_step": 1,
            "render_engine": "CYCLES", "render_device": "CPU", "render_settings": FAST_RENDER_SETTINGS,
            "video_settings": {"preset": "web_h264", "framerate": list(NTSC)},
        })["id"]

        # 1200s covers both the render itself (3 frames) and the
        # cold-start allowance if this test runs first under pytest -k.
        result = poll_for_completion(self.session, f"{self.base_url}/api/animations/{anim_id}/", timeout=1200)
        assert result["status"] == "DONE", f"Animation did not complete. Status: {result['status']}"
        assert result["total_frames"] == result["completed_frames"] == 3
        assert len(result["videos"]) == 1, result["videos"]
        first = self._video_done(result["videos"][0]["id"])

        second = self._post("/api/animation-videos/", {
            "animation": anim_id, "video_settings": {"preset": "web_h264", "framerate": 30},
        })
        assert second["id"] != first["id"], second
        second = self._video_done(second["id"])
        assert self._get(f"/api/animation-videos/{first['id']}/") == first, "the second video changed the first"

        for video, rate in ((first, NTSC), (second, (30, 1))):
            path = tmp_path / f"video_{video['id']}.mp4"
            media.download(self.session, f"{self.base_url}{video['download_url']}", path)
            media.assert_video(ffmpeg, path, 3, rate, "mp4")

        frames_zip = tmp_path / "frames.zip"
        media.download(self.session, f"{self.base_url}/api/animations/{anim_id}/download/", frames_zip)
        with zipfile.ZipFile(frames_zip) as archive:
            assert sorted(archive.namelist()) == [f"frame_{n:04d}.png" for n in (1, 2, 3)]

    def _get(self, path):
        resp = self.session.get(f"{self.base_url}{path}", timeout=30)
        assert resp.status_code == 200, f"GET {path} failed: {resp.status_code} {resp.text}"
        return resp.json()

    def _video_done(self, video_id):
        """The video record once it is DONE (polled against a deadline)."""
        video = poll_for_completion(self.session, f"{self.base_url}/api/animation-videos/{video_id}/", timeout=300)
        assert video["status"] == "DONE", f"Video {video_id}: {video['status']} {video.get('error')}"
        assert video["download_url"], video
        return video

    def _post(self, path, body):
        resp = self.session.post(f"{self.base_url}{path}", json=body, timeout=30)
        assert resp.status_code in (200, 201), f"POST {path} failed: {resp.status_code} {resp.text}"
        return resp.json()

    def _create_tiled_job_with_held_tile(self):
        """Create the 3x3 tiled job and pause one tile before any tile can be claimed (#267 pattern)."""
        self._post("/api/queue-settings/pause/", {})
        try:
            tiled = self._post("/api/tiled-jobs/", {
                "name": "E2E Tiled Render", "project": self.project_id, "asset_id": self.scene_asset_id,
                "final_resolution_x": checks.SIZE, "final_resolution_y": checks.SIZE,
                "tile_count_x": checks.GRID, "tile_count_y": checks.GRID,
                "render_engine": "CYCLES", "render_device": "CPU", "render_settings": checks.EXACT_SETTINGS,
            })
            jobs = checks.tile_jobs(self.session, self.base_url, tiled["id"])
            self._post(f"/api/jobs/{jobs[checks.HELD_TILE]['id']}/pause/", {})
        finally:
            self._post("/api/queue-settings/resume/", {})
        return tiled["id"], jobs

    def test_tiled_render(self):
        """#392, spec test 7 (VO-TILE-1, VO-TILE-3): a 3x3 tiled render is pixel-exact.

        At 96x96 the old ``round(i / 3, 6)`` borders give tiles 31, 33 and
        32 px wide. Every tile must be exactly 32x32 px, and the assembled
        image must equal a plain render of the same scene and settings
        pixel for pixel. One tile is held back so the others can be measured
        before the assembler deletes the tile files; the held tile is
        checked by the assembler's own size check (VO-TILE-3). Besides
        denoising and adaptive sampling, ``render.dither_intensity`` is 0:
        the 8-bit dither noise follows the pixel position inside the
        rendered buffer, so a cropped tile would get other noise than the
        same region of the plain render.
        """
        tiled_id, jobs = self._create_tiled_job_with_held_tile()
        plain = self._post("/api/jobs/", {
            "name": "E2E Plain Render For Tiles", "asset_id": self.scene_asset_id,
            "output_file_pattern": "renders/plain_for_tiles_####.png", "start_frame": 1, "end_frame": 1,
            "render_engine": "CYCLES", "render_device": "CPU", "render_settings": checks.PLAIN_SETTINGS,
        })

        # 1200 s covers the cold-start allowance if this test runs first under pytest -k.
        problems = checks.tile_size_problems(self.session, self.base_url, jobs, timeout=1200)
        assert not problems, problems

        self._post(f"/api/jobs/{jobs[checks.HELD_TILE]['id']}/unpause/", {})
        result = poll_for_completion(self.session, f"{self.base_url}/api/tiled-jobs/{tiled_id}/", timeout=600)
        assert result["status"] == "DONE", f"Tiled job: {result['status']} {result.get('error_message')}"
        assert result["completed_tiles"] == result["total_tiles"] == checks.GRID * checks.GRID
        assembled = checks.download_image(self.session, self.base_url, result["output_file"])
        assert assembled.size == (checks.SIZE, checks.SIZE)

        plain_done = checks.wait_done(self.session, self.base_url, plain["id"], timeout=600)
        reference = checks.download_image(self.session, self.base_url, plain_done["output_file"])
        assert reference.size == (checks.SIZE, checks.SIZE)
        box = checks.differing_box(assembled, reference)
        assert box is None, f"the assembled image differs from the plain render in {box}"
