# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Helpers for the pixel-exact tiled render e2e test (#392, spec test 7).

The test renders one scene twice at the same size and settings: as a 3x3
tiled job and as one plain job. Every setting that could make a tile differ
from the same region of the plain render is off: Cycles denoising and
adaptive sampling (spec test 7), and the 8-bit dither, whose noise follows
the pixel position inside the rendered buffer, so a cropped tile would get
other noise than the plain render.

At 96 px a 3-way split has edges 0, 32, 64, 96. The old borders,
``round(i / 3, 6)``, put the first edge at
``floor(float32(0.333333) * 96) = 31``: tiles 31, 33 and 32 px wide. So
every tile must be exactly 32x32 px.
"""

import io

from PIL import Image, ImageChops

from tests.e2e.helpers import poll_for_completion

SIZE = 96
GRID = 3
EXACT_SETTINGS = {
    "cycles.samples": 4,
    "cycles.use_denoising": False,
    "cycles.use_adaptive_sampling": False,
    "render.dither_intensity": 0.0,
    "render.resolution_percentage": 100,
}
PLAIN_SETTINGS = dict(EXACT_SETTINGS, **{"render.resolution_x": SIZE, "render.resolution_y": SIZE})
# The tile held back from rendering while the others are checked: the
# assembler deletes every tile file once the last tile is done.
HELD_TILE = (1, 1)


def tile_edges(size, count):
    """Whole-pixel edges of a ``count``-way split of ``size`` (spec VO-TILE-1)."""
    return [i * size // count for i in range(count + 1)]


def expected_tile_size(x, y):
    edges = tile_edges(SIZE, GRID)
    return edges[x + 1] - edges[x], edges[y + 1] - edges[y]


def download_image(session, base_url, url):
    """The image at ``url`` (relative to ``base_url`` when it is a path), fully loaded."""
    full_url = url if url.startswith("http") else f"{base_url}{url}"
    resp = session.get(full_url, timeout=30)
    assert resp.status_code == 200, f"Download of {full_url} failed: HTTP {resp.status_code}"
    image = Image.open(io.BytesIO(resp.content))
    image.load()
    return image


def tile_jobs(session, base_url, tiled_id):
    """``{(x, y): job}`` of a tiled job's tiles (job names end in ``_Tile_<y>_<x>``)."""
    resp = session.get(f"{base_url}/api/jobs/", params={"tiled_job": tiled_id}, timeout=30)
    assert resp.status_code == 200, resp.text
    jobs = {}
    for job in resp.json():
        y, x = job["name"].rsplit("_Tile_", 1)[1].split("_")
        jobs[(int(x), int(y))] = job
    assert len(jobs) == GRID * GRID, f"expected {GRID * GRID} tiles, got {sorted(jobs)}"
    return jobs


def wait_done(session, base_url, job_id, timeout):
    result = poll_for_completion(session, f"{base_url}/api/jobs/{job_id}/", timeout=timeout)
    assert result["status"] == "DONE", f"Job {job_id}: {result['status']} {result.get('error_message')}"
    return result


def tile_size_problems(session, base_url, jobs, timeout):
    """Wait for every tile but ``HELD_TILE``; ``["tile (x, y) is WxH, expected ..."]`` for each wrong one."""
    problems = []
    for (x, y), job in sorted(jobs.items()):
        if (x, y) == HELD_TILE:
            continue
        done = wait_done(session, base_url, job["id"], timeout)
        size = download_image(session, base_url, done["output_file"]).size
        if size != expected_tile_size(x, y):
            problems.append(f"tile {(x, y)} is {size[0]}x{size[1]}, expected {expected_tile_size(x, y)}")
    return problems


def differing_box(first, second):
    """The bounding box of the pixels that differ (in ``first``'s mode), or None when equal."""
    return ImageChops.difference(first, second.convert(first.mode)).getbbox()
