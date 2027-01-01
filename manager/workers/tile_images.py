# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What makes a tile image usable, and where it goes in the image.

The image assembler and the requeue of a failed assembly (issue #642) both
judge a tile with :func:`read_tile`, so they cannot disagree;
:func:`probe_tile` judges the same way without reading the pixels.
"""

import logging
import re
import struct

from PIL import Image

from . import picture_work
from .constants import PILLOW_OPEN_FORMATS, RenderSettings
from .parent_status_rules import AssemblyError

logger = logging.getLogger(__name__)

# What Pillow's readers raise, besides OSError, for a damaged file.
DAMAGED = (SyntaxError, ValueError, TypeError, LookupError, ArithmeticError, struct.error, Image.DecompressionBombError)
TILE_COORD_REGEX = re.compile(r"_Tile_(\d+)_(\d+)$")
MISPLACED_TILES = (
    "The finished tiles do not fill every place of the image exactly once; create the job or animation again."
)


def tile_position(name):
    """``(x, y)`` from a tile job's name (``..._Tile_<y>_<x>``), or None."""
    match = TILE_COORD_REGEX.search(name)
    if not match:
        return None
    tile_y, tile_x = map(int, match.groups())
    return tile_x, tile_y


def tile_place(tile_x, tile_y):
    """The place of a tile for people: row, then column, as in its name."""
    return f"{tile_y}, {tile_x}"


def tile_positions(names, tile_counts):
    """The ``(x, y)`` of each tile name, in order (issue #644).

    Raises:
        AssemblyError: the names do not fill every place of the
            ``(tile_count_x, tile_count_y)`` grid exactly once.
    """
    positions = [tile_position(name) for name in names]
    grid = {(x, y) for x in range(tile_counts[0]) for y in range(tile_counts[1])}
    if len(positions) != len(grid) or set(positions) != grid:
        raise AssemblyError(MISPLACED_TILES)
    return positions


def read_tile(path, position, edges, prepare=None):
    """Open tile ``(x, y)``, check its size and read all its pixels.

    Args:
        path: the tile's image file.
        position: ``(x, y)``, a place inside the grid (the callers check it).
        edges: ``(x edges, y edges)`` in pixels (``tiling.tile_edges``).
        prepare: called with the opened image before its pixels are read.

    Returns:
        The loaded image; the caller closes it.

    Raises:
        AssemblyError: the image cannot be used (missing, not readable as an
            image, or the wrong size).
        OSError: the file could not be reached (disk or permission trouble);
            this says nothing about the image.
    """
    def load(image):
        if prepare:
            prepare(image)
        image.load()
        return image

    return _judged(path, position, edges, load)


def probe_tile(path, position, edges, probe):
    """``probe(image)`` of the opened tile, whose pixels are not read; errors as :func:`read_tile`."""
    def look(image):
        with image:
            return probe(image)

    return _judged(path, position, edges, look)


def _judged(path, position, edges, use):
    """``use`` the opened tile of the right size; every failure as :func:`read_tile` words it."""
    tile_x, tile_y = position
    edges_x, edges_y = edges
    label = tile_place(tile_x, tile_y)
    expected = (edges_x[tile_x + 1] - edges_x[tile_x], edges_y[tile_y + 1] - edges_y[tile_y])
    try:
        return _open(path, expected, label, use)
    except AssemblyError:
        raise
    except FileNotFoundError as exc:
        raise AssemblyError(f"The image of tile {label} is missing.") from exc
    except OSError as exc:
        # Pillow's own errors (not an image, truncated) carry no strerror.
        if exc.strerror is None:
            raise AssemblyError(f"The image of tile {label} could not be read.") from exc
        raise
    except picture_work.Refused as exc:  # a ValueError: before DAMAGED
        logger.warning("The image of tile %s (%s) is not read: %s.", label, path, exc)
        raise AssemblyError(f"The image of tile {label} could not be read.") from exc
    except DAMAGED as exc:
        raise AssemblyError(f"The image of tile {label} could not be read.") from exc


def _open(path, expected, label, use):
    image = picture_work.open_picture(path, PILLOW_OPEN_FORMATS)
    try:
        if image.size != expected:
            raise AssemblyError(
                f"Tile {label} is {image.size[0]}x{image.size[1]} px, expected {expected[0]}x{expected[1]}."
            )
        picture_work.check(image)
        return use(image)
    except BaseException:
        image.close()
        raise


def frame_resolution(completed_jobs):
    """Final frame resolution, read from a child tile job's settings."""
    first_job = completed_jobs.first()
    if not first_job or not first_job.render_settings:
        raise AssemblyError("Cannot determine final resolution; first tile job has no render settings.")
    resolution_x = first_job.render_settings.get(RenderSettings.RESOLUTION_X)
    resolution_y = first_job.render_settings.get(RenderSettings.RESOLUTION_Y)
    if not resolution_x or not resolution_y:
        raise AssemblyError("Child job render settings are missing resolution data.")
    return resolution_x, resolution_y
