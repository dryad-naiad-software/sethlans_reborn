# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
16-bit greyscale renders keep their greys in the 8-bit thumbnail the manager
makes (#662): each pixel becomes its high byte, in both byte orders Pillow
keeps such a picture in.  Joined tiles stay 16-bit (test_tiles16_join.py, #663).
"""
import io
import struct
from types import SimpleNamespace

import pytest
from PIL import Image

from workers.image_utils import generate_thumbnail

SOURCES = [("PNG", "I;16"), ("TIFF", "I;16B")]  # little- and big-endian in memory
VALUES = [0x0000, 0x00FF, 0x0100, 0x1234, 0x7FFF, 0x8000, 0xFF00, 0xFFFF]


def _grey16(path, image_format, mode, size, values):
    """Write a real 16-bit grey file in ``mode``'s byte order."""
    order = ">" if mode == "I;16B" else "<"
    Image.frombytes(mode, size, struct.pack(f"{order}{len(values)}H", *values)).save(path, image_format)
    return path


@pytest.mark.parametrize("image_format, mode", SOURCES)
def test_thumbnail_is_eight_bit_with_the_same_greys(image_format, mode, tmp_path):
    """#662: the thumbnail of a 16-bit grey render is 8-bit grey, right in both byte orders."""
    values = ([0x1200, 0x1201] * 128 + [0xAB00, 0xAB01] * 128) * 320  # neighbours differ: a resize mixes them
    path = _grey16(tmp_path / "render", image_format, mode, (512, 320), values)
    field = SimpleNamespace(name="render", open=lambda mode="rb": open(path, mode))

    with Image.open(io.BytesIO(generate_thumbnail(field).read())) as thumbnail:
        assert thumbnail.mode == "L"
        assert (thumbnail.getpixel((60, 80)), thumbnail.getpixel((200, 80))) == (0x12, 0xAB)
