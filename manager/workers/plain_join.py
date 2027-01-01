# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Joining 8-bit tiles, a row of tiles at a time.

Only the pixels of one row of tiles are in memory, whatever the size of the picture.  JPEG is the exception:
Pillow writes one only from the whole picture.  ``tile_limits`` bounds both when a render is created.
"""

from PIL import Image

from .colour_tags import icc_for, png_tags
from .picture_writers import TiffWriter
from .plain_writers import PlainPngWriter, bmp_writer, tga_writer
from .tile_images import read_tile
from .tile_kind import UNASSOCIATED


def _rows_of_tiles(placed, edges, mode, rows):
    """The picture's part that the tile rows ``rows`` (a range) fill, as one image.

    Blender's border y grows upward, so the tiles of row ``y`` start
    ``edge_y[y + 1]`` pixels above the bottom of the picture.
    """
    edges_x, edges_y = edges
    top = edges_y[rows.stop]
    joined = Image.new(mode, (edges_x[-1], top - edges_y[rows.start]))
    for path, position in placed:
        tile_x, tile_y = position
        if tile_y in rows:
            with read_tile(path, position, edges) as tile:
                joined.paste(tile if tile.mode == mode else tile.convert(mode), (edges_x[tile_x], top - edges_y[tile_y + 1]))
    return joined


def _writer(pillow_format, size, first, out):
    if pillow_format == 'TIFF':
        return TiffWriter(out, size, 4, UNASSOCIATED, False, icc_for(first, grey=False), bits=8)
    if pillow_format == 'BMP':
        return bmp_writer(out, size)
    if pillow_format == 'TGA':
        return tga_writer(out, size)
    return PlainPngWriter(out, size, 4, png_tags(first, 6))


def join_plain(placed, first, edges, pillow_format, quality, out):
    """Write the joined 8-bit picture to the file ``out``.

    Args:
        placed: ``(tile path, (x, y))`` pairs; tile row 0 is the bottom one.
        first: the ``TileKind`` of the first tile, which gives the colour tags.
        edges: ``(x edges, y edges)`` in pixels.
        pillow_format: ``'PNG'``, ``'TIFF'``, ``'BMP'``, ``'TGA'`` or ``'JPEG'``.
        quality: of a JPEG, 1 to 100.
        out: a binary file to write to.
    """
    size, tile_rows = (edges[0][-1], edges[1][-1]), range(len(edges[1]) - 1)
    if pillow_format == 'JPEG':
        picture = _rows_of_tiles(placed, edges, 'RGB', tile_rows)
        picture.save(out, format='JPEG', quality=quality, icc_profile=icc_for(first, grey=False))
        return
    writer = _writer(pillow_format, size, first, out)
    mode = 'RGB' if pillow_format == 'BMP' else 'RGBA'
    for row in tile_rows if writer.bottom_up else reversed(tile_rows):
        writer.add_rows(_rows_of_tiles(placed, edges, mode, range(row, row + 1)))  # not kept: the next one needs its room
    writer.finish()
