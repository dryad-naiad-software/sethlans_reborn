# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
16-bit greyscale renders keep their greys in the 8-bit pictures the manager
makes (#662): each pixel becomes its high byte, in both byte orders Pillow
keeps such a picture in.
"""
import io
import struct
from types import SimpleNamespace

import pytest
from PIL import Image

from workers.image_assembler import _stitch_tiles
from workers.image_utils import generate_thumbnail

SOURCES = [("PNG", "I;16"), ("TIFF", "I;16B")]  # little- and big-endian in memory
VALUES = [0x0000, 0x00FF, 0x0100, 0x1234, 0x7FFF, 0x8000, 0xFF00, 0xFFFF]
GREYS = [0, 0, 1, 18, 127, 128, 255, 255]


def _grey16(path, image_format, mode, size, values):
    """Write a real 16-bit grey file in ``mode``'s byte order."""
    order = ">" if mode == "I;16B" else "<"
    Image.frombytes(mode, size, struct.pack(f"{order}{len(values)}H", *values)).save(path, image_format)
    return path


@pytest.mark.parametrize("output_format", ["PNG", "BMP"])  # an RGBA and an RGB picture
@pytest.mark.parametrize("image_format, mode", SOURCES)
def test_assembled_greys_are_the_tiles_high_bytes(image_format, mode, output_format, tmp_path):
    """#662: 16-bit grey tiles are scaled to 8 bits, not clipped to white."""
    jobs = []
    for row, values in enumerate([VALUES, VALUES[::-1]]):  # tile row 0 is the bottom one
        path = _grey16(tmp_path / f"tile{row}", image_format, mode, (8, 1), values)
        jobs.append(SimpleNamespace(name=f"j_Tile_{row}_0", output_file=SimpleNamespace(path=str(path))))

    data, _ = _stitch_tiles(jobs, (8, 2), (1, 2), {"render.image_settings.file_format": output_format})

    with Image.open(io.BytesIO(data)) as result:
        pixels = list(result.convert("RGBA").get_flattened_data())
    assert pixels == [(grey, grey, grey, 255) for grey in GREYS[::-1] + GREYS]


@pytest.mark.parametrize("image_format, mode", SOURCES)
def test_thumbnail_is_eight_bit_with_the_same_greys(image_format, mode, tmp_path):
    """#662: the thumbnail of a 16-bit grey render is 8-bit grey, right in both byte orders."""
    values = ([0x1200, 0x1201] * 128 + [0xAB00, 0xAB01] * 128) * 320  # neighbours differ: a resize mixes them
    path = _grey16(tmp_path / "render", image_format, mode, (512, 320), values)
    field = SimpleNamespace(name="render", open=lambda mode="rb": open(path, mode))

    with Image.open(io.BytesIO(generate_thumbnail(field).read())) as thumbnail:
        assert thumbnail.mode == "L"
        assert (thumbnail.getpixel((60, 80)), thumbnail.getpixel((200, 80))) == (0x12, 0xAB)
