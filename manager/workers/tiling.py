# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pixel-exact tile geometry for tiled renders (issue #392).

Blender stores each render border as a 32-bit float and crops a tile at
``floor(border * size)``.  A border sent as ``round(i / n, 6)`` can land a
hair below the pixel edge (``0.333333 * 1920 = 639.999...``), so a tile came
out one pixel narrow and the next one pixel wide.

Here every split works on whole pixels: the edges of an n-tile split of a
size are ``i * size // n``, and each border is sent half a pixel inside its
edge, ``(edge + 0.5) / size``, so the float32 floor is the exact edge for
every size up to Blender's 65536.  The tile spawners and the assembler use
the same edges, so the tile Blender renders is the tile the assembler
expects.

Tiled renders also honour ``render.resolution_percentage``: the effective
size is ``res * pct // 100`` (Blender's own integer rule), and each tile is
sent that effective size with the percentage at 100.
"""

from .constants import RenderSettings

# Blender's largest render width or height, in pixels.
MAX_SIZE = 65536

MISSING_TILED_RESOLUTION = "A tiled animation needs render.resolution_x and render.resolution_y."


def effective_size(res, pct):
    """Pixels Blender renders for resolution *res* at *pct* percent."""
    return res * pct // 100


def tile_edges(size, count):
    """Pixel edges of a *count*-tile split of *size*: ``count + 1`` values.

    Raises ``ValueError`` when a tile would have no pixels.
    """
    if count < 1 or size < count:
        raise ValueError(f"A size of {size} px cannot be split into {count} tiles.")
    return [i * size // count for i in range(count + 1)]


def border(edge, size):
    """Blender border value for pixel *edge* of *size*.

    ``0.0`` and ``1.0`` at the image sides; otherwise half a pixel inside
    the edge, so Blender's ``floor(float32(border) * size)`` is *edge*.
    """
    if edge == 0:
        return 0.0
    if edge == size:
        return 1.0
    return (edge + 0.5) / size


def tile_render_settings(size_x, size_y, count_x, count_y, x, y):
    """Render settings for tile ``(x, y)`` of a ``count_x`` by ``count_y`` grid.

    *size_x* and *size_y* are the effective size (see ``effective_size``).
    ``y`` counts from the bottom, as Blender's border y grows upward.
    """
    edges_x = tile_edges(size_x, count_x)
    edges_y = tile_edges(size_y, count_y)
    return {
        RenderSettings.RESOLUTION_X: size_x,
        RenderSettings.RESOLUTION_Y: size_y,
        RenderSettings.RESOLUTION_PERCENTAGE: 100,
        RenderSettings.USE_BORDER: True,
        RenderSettings.CROP_TO_BORDER: True,
        RenderSettings.BORDER_MIN_X: border(edges_x[x], size_x),
        RenderSettings.BORDER_MAX_X: border(edges_x[x + 1], size_x),
        RenderSettings.BORDER_MIN_Y: border(edges_y[y], size_y),
        RenderSettings.BORDER_MAX_Y: border(edges_y[y + 1], size_y),
    }


def _positive_int(value, name):
    """*value* when it is an int of at least 1; ``ValueError`` otherwise."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer, got {value!r}.")
    return value


def tiled_render_size(res_x, res_y, render_settings):
    """Effective ``(width, height)`` of a tiled render.

    *res_x* and *res_y* are the resolution at 100 %; the percentage comes
    from *render_settings* (100 when absent).  Raises ``ValueError`` for a
    resolution or percentage that is not a positive integer, or an
    effective size over Blender's maximum (``MAX_SIZE``).
    """
    pct = (render_settings or {}).get(RenderSettings.RESOLUTION_PERCENTAGE)
    pct = 100 if pct is None else _positive_int(pct, RenderSettings.RESOLUTION_PERCENTAGE)
    size_x = effective_size(_positive_int(res_x, RenderSettings.RESOLUTION_X), pct)
    size_y = effective_size(_positive_int(res_y, RenderSettings.RESOLUTION_Y), pct)
    if size_x > MAX_SIZE or size_y > MAX_SIZE:
        raise ValueError(
            f"The effective size {size_x}x{size_y} px is larger than Blender's "
            f"maximum of {MAX_SIZE} px."
        )
    return size_x, size_y


def check_tiled_render(res_x, res_y, render_settings, count_x, count_y):
    """Effective ``(width, height)`` of a tiled render that can be split.

    Raises ``ValueError`` when ``tiled_render_size`` does, or when an axis
    cannot be split into tiles of at least one pixel.
    """
    size_x, size_y = tiled_render_size(res_x, res_y, render_settings)
    tile_edges(size_x, count_x)
    tile_edges(size_y, count_y)
    return size_x, size_y
