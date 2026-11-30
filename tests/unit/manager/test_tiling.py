# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for manager/workers/tiling.py (#392, VO-TILE-1, VO-TILE-6).

Blender stores a render border as a 32-bit float and crops a tile at
``floor(border * size)`` with the product also taken in float32.  The
``_blender_crop`` helper reproduces that with ``struct`` (numpy is not a
dependency): the border is rounded to float32, and so is the product.
"""

import math
import struct

import pytest

from workers import tiling
from workers.constants import RenderSettings

GRIDS = [2, 3, 4, 5]
SIZES = [30, 720, 1080, 1280, 1920, 2160, 3840, 4096, 65536]


def _f32(value):
    """*value* rounded to a 32-bit float, as Blender stores it."""
    return struct.unpack('f', struct.pack('f', value))[0]


def _blender_crop(border_value, size):
    """Pixel edge Blender crops at: ``floor(float32(border) * size)`` in float32."""
    return math.floor(_f32(_f32(border_value) * size))


class TestExactBorders:
    """The tile borders land on whole-pixel edges (#392, VO-TILE-1)."""

    @pytest.mark.parametrize('size', SIZES)
    @pytest.mark.parametrize('count', GRIDS)
    def test_borders_floor_to_edges_that_partition_the_size(self, count, size):
        """#392: every border floors back to its edge; the edges split the size into near-equal tiles."""
        edges = tiling.tile_edges(size, count)

        assert edges[0] == 0
        assert edges[-1] == size
        widths = [b - a for a, b in zip(edges, edges[1:])]
        assert len(widths) == count
        assert max(widths) - min(widths) <= 1
        assert [_blender_crop(tiling.border(edge, size), size) for edge in edges] == edges

    def test_old_rounded_border_reproduces_the_bug(self):
        """#392: ``round(1 / 3, 6)`` on 1920 px crops at 639, one pixel short of the 640 edge."""
        assert _blender_crop(round(1 / 3, 6), 1920) == 639
        assert _blender_crop(tiling.border(640, 1920), 1920) == 640

    def test_unrounded_edge_border_also_misses_without_half_pixel(self):
        """#392, VO-TILE-1: a plain ``edge / size`` misses edge 12 of 37 px; the half-pixel border hits it."""
        assert _blender_crop(12 / 37, 37) == 11
        assert _blender_crop(tiling.border(12, 37), 37) == 12

    def test_tile_render_settings_for_one_tile(self):
        """VO-TILE-1: tile (x=2, y=0) of 3x3 on 1920x1080 uses x edges for x, y edges for y, percentage 100."""
        assert tiling.tile_render_settings(1920, 1080, 3, 3, 2, 0) == {
            RenderSettings.RESOLUTION_X: 1920,
            RenderSettings.RESOLUTION_Y: 1080,
            RenderSettings.RESOLUTION_PERCENTAGE: 100,
            RenderSettings.USE_BORDER: True,
            RenderSettings.CROP_TO_BORDER: True,
            RenderSettings.BORDER_MIN_X: (1280 + 0.5) / 1920,
            RenderSettings.BORDER_MAX_X: 1.0,
            RenderSettings.BORDER_MIN_Y: 0.0,
            RenderSettings.BORDER_MAX_Y: (360 + 0.5) / 1080,
        }


class TestTileEdgesRefusals:
    """``tile_edges`` refuses a split with an empty tile (VO-TILE-1)."""

    @pytest.mark.parametrize('size,count', [(30, 0), (4, 5)], ids=['count_below_1', 'size_below_count'])
    def test_refuses_split_with_empty_tile(self, size, count):
        """VO-TILE-1: a count below 1 or a size below the count raises ValueError."""
        with pytest.raises(ValueError, match=f"A size of {size} px cannot be split into {count} tiles."):
            tiling.tile_edges(size, count)


class TestResolutionPercentage:
    """Tiled renders use Blender's effective size ``res * pct // 100`` (VO-TILE-6)."""

    @pytest.mark.parametrize('res,pct,expected', [
        ((1921, 1080), 33, (633, 356)),
        ((1999, 1001), 50, (999, 500)),
        ((101, 77), 67, (67, 51)),
    ])
    def test_matches_blender_probe_sizes(self, res, pct, expected):
        """VO-TILE-6: the sizes Blender itself rendered in the probe."""
        assert tiling.tiled_render_size(*res, {RenderSettings.RESOLUTION_PERCENTAGE: pct}) == expected

    @pytest.mark.parametrize('render_settings', [None, {}])
    def test_absent_percentage_is_100(self, render_settings):
        """VO-TILE-6: no percentage in the settings means the full resolution."""
        assert tiling.tiled_render_size(1920, 1080, render_settings) == (1920, 1080)

    @pytest.mark.parametrize('pct,error', [
        (100, None),
        (101, "^The effective size 66191x1090 px is larger than Blender's maximum of 65536 px\\.$"),
    ], ids=['at_max', 'over_max'])
    def test_effective_size_limited_to_blender_maximum(self, pct, error):
        """#392, VO-TILE-6: 65536 px at 100 % is allowed; at 101 % the effective width is over Blender's maximum."""
        settings = {RenderSettings.RESOLUTION_PERCENTAGE: pct}
        if error is None:
            assert tiling.tiled_render_size(tiling.MAX_SIZE, 1080, settings) == (65536, 1080)
        else:
            with pytest.raises(ValueError, match=error):
                tiling.tiled_render_size(tiling.MAX_SIZE, 1080, settings)

    @pytest.mark.parametrize('res_x,res_y,pct,name', [
        (None, 1080, 100, RenderSettings.RESOLUTION_X),
        (1920, None, 100, RenderSettings.RESOLUTION_Y),
        (True, 1080, 100, RenderSettings.RESOLUTION_X),
        (0, 1080, 100, RenderSettings.RESOLUTION_X),
        (1920, -1, 100, RenderSettings.RESOLUTION_Y),
        (1920, 1080, True, RenderSettings.RESOLUTION_PERCENTAGE),
        (1920, 1080, 0, RenderSettings.RESOLUTION_PERCENTAGE),
    ], ids=['missing_x', 'missing_y', 'bool_x', 'zero_x', 'negative_y', 'bool_pct', 'zero_pct'])
    def test_refuses_value_that_is_not_a_positive_int(self, res_x, res_y, pct, name):
        """VO-TILE-6: a missing, bool or non-positive resolution or percentage raises ValueError naming it."""
        settings = {RenderSettings.RESOLUTION_PERCENTAGE: pct}
        with pytest.raises(ValueError, match=f"^{name} must be a positive integer"):
            tiling.tiled_render_size(res_x, res_y, settings)
