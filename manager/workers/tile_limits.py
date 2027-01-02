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

A 16-bit TIFF takes up to 8 bytes a pixel (#951).  The join compresses it only when the tiles are compressed, and how
much that saves depends on the picture (a noisy one: next to nothing), so the limit counts it as not compressed.
When the settings name no colour mode, the scene decides and the manager does not know it: the limit is then that of
a picture without transparency, which surely can be joined.  One with transparency above 535 million pixels can
still fail at joining.  When they name no colour depth, as from the web app, 4 bytes a pixel are counted, and a
16-bit scene above 713 million pixels (535 million with transparency) can still fail at joining.
"""

from PIL import Image

from . import tiling

MAX_PIXELS = 65536 * 32768
MAX_JPEG_PIXELS = 32768 * 32768
MAX_ROW_PIXELS = 32768 * 16384
MAX_TILE_PIXELS = 2 * Image.MAX_IMAGE_PIXELS
# What fits in the 4 GiB of a file: a TIFF with room for the colour profile and the directory; a BMP at 3 bytes a
# pixel, with room for the bytes that fill up each row.
MAX_TIFF_BYTES = 4_280_000_000
MAX_BMP_PIXELS = 1_431_000_000
LONGEST_SIDE = {'JPEG': 65500, 'TARGA': 65535}  # of the JPEG library; 16 bits in a Targa's header


def _largest_span(size, count):
    edges = tiling.tile_edges(size, count)
    return max(after - before for before, after in zip(edges, edges[1:]))


def _tiff_pixel_bytes(color_depth, color_mode):
    """The bytes a pixel of the joined TIFF is counted with, from what the render settings name.

    8-bit tiles are always joined with transparency.  16-bit ones keep their channels; without a named colour mode they
    count as RGB, so no RGB picture that can be joined is refused.  Named grey ones (2 bytes) keep the 8-bit limit.
    """
    if color_depth != '16' or color_mode == 'BW':
        return 4
    return 8 if color_mode == 'RGBA' else 6


def check_tile_limits(size, tile_counts, output_format, color_depth=None, color_mode=None):
    """Raise ``ValueError`` with a plain sentence when the joined picture would be too large.

    Args:
        size: effective ``(width, height)`` of the picture, which can be split into the tiles.
        tile_counts: ``(tile_count_x, tile_count_y)``.
        output_format: Blender's name of the format.
        color_depth: ``'8'`` or ``'16'`` as named by the render settings; None when the scene decides.
        color_mode: Blender's ``'BW'``, ``'RGB'`` or ``'RGBA'``, likewise; not validated, any other value is unknown.
    """
    width, height = size
    _check_picture(width, height, output_format)
    _check_file(width * height, output_format, _tiff_pixel_bytes(color_depth, color_mode))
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


def _check_file(pixels, output_format, tiff_pixel_bytes):
    """The 4 GiB of a TIFF or BMP file; 8 bits are named as a way out only where they are one."""
    if output_format == 'TIFF' and pixels * tiff_pixel_bytes > MAX_TIFF_BYTES:
        others = "PNG, 8 bits" if pixels * 4 <= MAX_TIFF_BYTES else "PNG"
        raise ValueError(f"The picture is too large for a TIFF file; choose {others} or a smaller size.")
    if output_format == 'BMP' and pixels > MAX_BMP_PIXELS:
        raise ValueError("The picture is too large for a BMP file; choose PNG or a smaller size.")
