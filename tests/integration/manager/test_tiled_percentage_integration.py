# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Tiled renders honour ``render.resolution_percentage`` (#392, VO-TILE-6).

Blender renders ``res * pct // 100`` pixels.  A tiled render at 50 % must
send each tile that effective size (percentage 100) and stitch the tiles
on the effective size's edges, so the result is the size Blender would
have rendered.  Each test runs the real chain: API create, tile outputs
written as each tile job's file, DONE saves, the post-commit assembly.
"""

import io

import pytest
from django.core.files.base import ContentFile
from PIL import Image

from workers.constants import RenderSettings, TilingConfiguration
from workers.models import (
    Animation, AnimationFrameStatus, Job, JobStatus, TiledJob, TiledJobStatus,
)

HALF_HD = {RenderSettings.RESOLUTION_PERCENTAGE: 50}
TILE_SIZE = (480, 270)  # a quarter of 960x540, the 50 % size of 1920x1080


@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')


def _finish_tiles(tiles, capture):
    """Write a TILE_SIZE PNG as each tile's output, save DONE, run on_commit."""
    buffer = io.BytesIO()
    Image.new('RGBA', TILE_SIZE, (255, 0, 0, 255)).save(buffer, format='PNG')
    with capture(execute=True):
        for tile in tiles:
            tile.output_file.save(f'{tile.name}.png', ContentFile(buffer.getvalue()), save=False)
            tile.status = JobStatus.DONE
            tile.render_time_seconds = 1
            tile.save()


def _image_size(field):
    with Image.open(field.path) as image:
        return image.size


@pytest.mark.django_db
class TestTiledPercentageIntegration:

    def test_tiled_job_at_half_size_tiles_and_assembles_at_960x540(
        self, media_root, admin_client, project, asset,
        django_capture_on_commit_callbacks,
    ):
        """#392 / VO-TILE-6: 1920x1080 at 50 %, 2x2, tiles and stitches at 960x540."""
        resp = admin_client.post('/api/tiled-jobs/', data={
            'name': 'PctTiled01', 'project': str(project.pk), 'asset_id': asset.pk,
            'final_resolution_x': 1920, 'final_resolution_y': 1080,
            'tile_count_x': 2, 'tile_count_y': 2, 'render_settings': HALF_HD,
        }, format='json')
        assert resp.status_code == 201, resp.data
        tiled = TiledJob.objects.get(name='PctTiled01')
        tiles = list(Job.objects.filter(tiled_job=tiled))

        left = Job.objects.get(name='PctTiled01_Tile_0_0').render_settings
        assert left[RenderSettings.RESOLUTION_X] == 960
        assert left[RenderSettings.RESOLUTION_Y] == 540
        assert left[RenderSettings.RESOLUTION_PERCENTAGE] == 100
        assert left[RenderSettings.BORDER_MAX_X] == (480 + 0.5) / 960

        _finish_tiles(tiles, django_capture_on_commit_callbacks)

        tiled.refresh_from_db()
        assert tiled.status == TiledJobStatus.DONE, tiled.error_message
        assert _image_size(tiled.output_file) == (960, 540)

    def test_tiled_animation_at_half_size_assembles_at_960x540(
        self, media_root, admin_client, project, asset,
        django_capture_on_commit_callbacks,
    ):
        """#392 / VO-TILE-6: a 2x2 tiled animation frame at 50 % stitches at 960x540."""
        resp = admin_client.post('/api/animations/', data={
            'name': 'PctAnim01', 'project': str(project.pk), 'asset_id': asset.pk,
            'output_file_pattern': '//render/f_####.png',
            'start_frame': 1, 'end_frame': 1, 'frame_step': 1,
            'tiling_config': TilingConfiguration.TILE_2X2,
            'render_settings': {
                RenderSettings.RESOLUTION_X: 1920, RenderSettings.RESOLUTION_Y: 1080, **HALF_HD,
            },
        }, format='json')
        assert resp.status_code == 201, resp.data
        frame = Animation.objects.get(name='PctAnim01').frames.get()

        _finish_tiles(list(Job.objects.filter(animation_frame=frame)), django_capture_on_commit_callbacks)

        frame.refresh_from_db()
        assert frame.status == AnimationFrameStatus.DONE, frame.error_message
        assert _image_size(frame.output_file) == (960, 540)
