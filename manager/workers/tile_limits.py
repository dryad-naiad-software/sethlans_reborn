# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How large a tiled picture may be, so that the manager can put it together.

Checked when the render is created: otherwise the farm would render every tile of a picture that cannot be joined.
The limits bound what the manager holds in memory at one time:

* **A whole JPEG**, :data:`MAX_JPEG_PIXELS`: it is joined in memory, at 4 bytes a pixel, so in about 4 GiB.  This is
  4 times a picture of 16,384 x 16,384 and twice an A0 poster at 600 dpi.
* **One row of tiles**, :data:`MAX_ROW_PIXELS`: all other kinds are joined a row of tiles at a time.  8-bit ones take
  4 bytes a pixel, so about 2 GiB; 16-bit ones take 8, and with the tile being read about 4 to 6 GiB.
* **One tile**: Pillow opens no larger picture.

The whole picture of the other kinds costs time and disk space, not memory: :data:`MAX_PIXELS` allows a panorama of
65,536 x 32,768.  A TIFF and a BMP can hold no more than 4 GiB, and some kinds have a longest side.
"""

from PIL import Image

from . import tiling

MAX_PIXELS = 65536 * 32768
MAX_JPEG_PIXELS = 32768 * 32768
MAX_ROW_PIXELS = 32768 * 16384
MAX_TILE_PIXELS = 2 * Image.MAX_IMAGE_PIXELS
# What fits in the 4 GiB of a file: a TIFF at 4 bytes a pixel, with room for the colour profile and the directory; a
# BMP at 3 bytes, with room for the bytes that fill up each row.
MAX_FILE_PIXELS = {'TIFF': 1_070_000_000, 'BMP': 1_431_000_000}
LONGEST_SIDE = {'JPEG': 65500, 'TARGA': 65535}  # of the JPEG library; 16 bits in a Targa's header


def _largest_span(size, count):
    edges = tiling.tile_edges(size, count)
    return max(after - before for before, after in zip(edges, edges[1:]))


def check_tile_limits(size, tile_counts, output_format):
    """Raise ``ValueError`` with a plain sentence when the joined picture would be too large.

    Args:
        size: effective ``(width, height)`` of the picture, which can be split into the tiles.
        tile_counts: ``(tile_count_x, tile_count_y)``.
        output_format: Blender's name of the format.
    """
    width, height = size
    _check_picture(width, height, output_format)
    tile_width, tile_height = (_largest_span(side, count) for side, count in zip(size, tile_counts))
    if tile_width * tile_height > MAX_TILE_PIXELS:
        raise ValueError(f"Tiles of {tile_width}x{tile_height} px are too large for the manager to read; use more tiles.")
    if width * tile_height > MAX_ROW_PIXELS:
        raise ValueError(
            f"A row of tiles of {width}x{tile_height} px is too large for the manager; use more rows of tiles."
        )


def _check_picture(width, height, output_format):
    """The limits of the whole picture, whatever its tiles."""
    pixels = width * height
    if pixels > MAX_PIXELS:
        raise ValueError(
            f"A picture of {width}x{height} px is too large to be put together from tiles; "
            f"the most is 65536x32768 px, or as many pixels in another shape."
        )
    longest = LONGEST_SIDE.get(output_format)
    if longest and max(width, height) > longest:
        raise ValueError(f"A {output_format} picture can be at most {longest} px wide and high; choose PNG or a smaller size.")
    if output_format == 'JPEG' and pixels > MAX_JPEG_PIXELS:
        raise ValueError(
            f"A JPEG picture of {width}x{height} px is too large to be put together from tiles; "
            f"the most is 32768x32768 px, or as many pixels in another shape. Choose PNG or a smaller size."
        )
    if pixels > MAX_FILE_PIXELS.get(output_format, MAX_PIXELS):
        raise ValueError(f"The picture is too large for a {output_format} file; choose PNG or a smaller size.")
