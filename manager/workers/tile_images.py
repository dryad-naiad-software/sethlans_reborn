# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What makes a tile image usable.

The image assembler and the requeue of a failed assembly (issue #642) both
judge a tile with :func:`read_tile`, so they cannot disagree.
"""

import re

from PIL import Image

from .constants import PILLOW_OPEN_FORMATS, RenderSettings
from .parent_status_rules import AssemblyError

TILE_COORD_REGEX = re.compile(r"_Tile_(\d+)_(\d+)$")


def tile_position(name):
    """``(x, y)`` from a tile job's name (``..._Tile_<y>_<x>``), or None."""
    match = TILE_COORD_REGEX.search(name)
    if not match:
        return None
    tile_y, tile_x = map(int, match.groups())
    return tile_x, tile_y


def read_tile(path, position, edges):
    """Open tile ``(x, y)``, check its size and read all its pixels.

    Args:
        path: the tile's image file.
        position: ``(x, y)`` in the grid.
        edges: ``(x edges, y edges)`` in pixels (``tiling.tile_edges``).

    Returns:
        The loaded image; the caller closes it.

    Raises:
        AssemblyError: the image cannot be used (outside the grid, missing,
            not readable as an image, or the wrong size).
        OSError: the file could not be reached (disk or permission trouble);
            this says nothing about the image.
    """
    tile_x, tile_y = position
    edges_x, edges_y = edges
    label = f"{tile_y}_{tile_x}"
    if tile_x >= len(edges_x) - 1 or tile_y >= len(edges_y) - 1:
        raise AssemblyError(f"Tile {label} is outside the {len(edges_x) - 1}x{len(edges_y) - 1} grid.")
    expected = (edges_x[tile_x + 1] - edges_x[tile_x], edges_y[tile_y + 1] - edges_y[tile_y])
    try:
        return _load(path, expected, label)
    except AssemblyError:
        raise
    except FileNotFoundError as exc:
        raise AssemblyError(f"The image of tile {label} is missing.") from exc
    except OSError as exc:
        # Pillow's own errors (not an image, truncated) carry no strerror.
        if exc.strerror is None:
            raise AssemblyError(f"The image of tile {label} could not be read.") from exc
        raise
    except (SyntaxError, ValueError) as exc:  # Pillow's decoders raise these for a damaged file too
        raise AssemblyError(f"The image of tile {label} could not be read.") from exc


def _load(path, expected, label):
    image = Image.open(path, formats=PILLOW_OPEN_FORMATS)
    try:
        if image.size != expected:
            raise AssemblyError(
                f"Tile {label} is {image.size[0]}x{image.size[1]} px, expected {expected[0]}x{expected[1]}."
            )
        image.load()
    except BaseException:
        image.close()
        raise
    return image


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
