# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A tiled job and an animation frame of 16-bit tiles end as 16-bit pictures with a thumbnail (#663)."""
import pytest
from PIL import Image

from tests._tiles16_files import read_png, samples, write_png
from workers import image_assembler
from workers.models import AnimationFrame, AnimationFrameStatus, TiledJob, TiledJobStatus

from .requeue_tile_helpers import anim, media_root, tile_path, tiled, tiles_of

__all__ = ['anim', 'media_root', 'tiled']


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['tiled-job', 'frame'])
def test_16_bit_tiles_end_in_a_16_bit_picture_and_a_thumbnail(request, kind):
    """#663: DONE, every sample of every tile in the picture, an 8-bit thumbnail."""
    if kind == 'tiled-job':
        parent = request.getfixturevalue('tiled')
        TiledJob.objects.filter(pk=parent.pk).update(status=TiledJobStatus.ASSEMBLING)
        assemble, done = image_assembler.assemble_tiled_job_image, TiledJobStatus.DONE
    else:
        parent = request.getfixturevalue('anim').frames.order_by('frame_number').first()
        AnimationFrame.objects.filter(pk=parent.pk).update(status=AnimationFrameStatus.ASSEMBLING)
        assemble, done = image_assembler.assemble_animation_frame_image, AnimationFrameStatus.DONE
    tiles = {}
    for number, job in enumerate(tiles_of(parent)):
        tile_y, tile_x = map(int, job.name.split('_')[-2:])
        tiles[tile_x, tile_y] = samples(32, 32, 4, seed=number)
        write_png(tile_path(job), 32, 32, 4, tiles[tile_x, tile_y])

    assemble(parent.pk)

    parent.refresh_from_db()
    assert parent.status == done, parent.error_message
    width, height, channels, depth, _, _, joined = read_png(parent.output_file.read())
    assert (width, height, channels, depth) == (64, 64, 4, 16)
    for (x, y), data in tiles.items():
        top = 32 * (1 - y)  # tile row 0 is the bottom one
        rows = [joined[((top + i) * 64 + 32 * x) * 8:((top + i) * 64 + 32 * x + 32) * 8] for i in range(32)]
        assert b''.join(rows) == data
    with Image.open(parent.thumbnail.path) as thumbnail:
        assert (thumbnail.mode, thumbnail.width) == ('RGBA', 256)
