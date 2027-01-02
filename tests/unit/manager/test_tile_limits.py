# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A tiled picture too large for the manager to put together is refused when it is created, with a plain reason."""
import io

import pytest
from rest_framework import serializers

from workers.constants import RenderSettings
from workers.parent_status_rules import AssemblyError
from workers.picture_writers import TiffWriter
from workers.serializers.validation_utils import validate_tiled_render
from workers.tile_kind import MAX_PROFILE, UNASSOCIATED
from workers.tile_limits import check_tile_limits


@pytest.mark.parametrize("size, counts, output", [
    ((16384, 16384), (2, 2), "JPEG"),
    ((16384, 16384), (4, 4), "TIFF"),
    ((19866, 28087), (4, 4), "JPEG"),
    ((32768, 32768), (4, 4), "JPEG"),
    ((65536, 32768), (8, 4), "PNG"),
    ((37837, 37820), (4, 4), "BMP"),
], ids=["16k-jpeg", "16k-tiff", "a0-at-600-dpi", "largest-jpeg", "64k-panorama", "largest-bmp"])
def test_real_sizes_are_allowed(size, counts, output):
    """The limits are far above posters and 16K x 16K pictures."""
    check_tile_limits(size, counts, output)


@pytest.mark.parametrize("size, counts, output, reason", [
    ((65536, 32769), (8, 8), "PNG", "A picture of 65536x32769 px is too large to be put together from tiles"),
    ((32769, 32768), (4, 4), "JPEG", "A JPEG picture of 32769x32768 px is too large to be put together from tiles"),
    ((65501, 4000), (4, 4), "JPEG", "A JPEG picture can be at most 65500 px wide and high"),
    ((4000, 65536), (4, 4), "TARGA", "A TARGA picture can be at most 65535 px wide and high"),
    ((32768, 32768), (4, 4), "TIFF", "The picture is too large for a TIFF file"),
    ((37838, 37838), (4, 4), "BMP", "The picture is too large for a BMP file"),
    ((16384, 16384), (1, 1), "PNG", "Tiles of 16384x16384 px are too large for the manager to read; use more tiles"),
    ((32768, 32768), (8, 1), "PNG", "A row of tiles of 32768x32768 px is too large for the manager"),
], ids=["pixels", "jpeg-pixels", "jpeg-side", "targa-side", "tiff", "bmp", "tile", "row"])
def test_what_cannot_be_joined_is_refused(size, counts, output, reason):
    """Otherwise the manager runs out of memory, or the join fails once every tile is rendered."""
    with pytest.raises(ValueError) as failure:
        check_tile_limits(size, counts, output)

    assert str(failure.value).startswith(reason)


def test_the_size_counts_with_its_percentage():
    """The limit is on the pixels that are rendered; the refusal is an ordinary validation error (400)."""
    half, whole = ({RenderSettings.RESOLUTION_PERCENTAGE: percentage} for percentage in (50, 100))

    validate_tiled_render(65536, 65536, half, (4, 4))
    with pytest.raises(serializers.ValidationError, match="too large to be put together"):
        validate_tiled_render(65536, 65536, whole, (16, 16))


def _tiff(**named):
    return {
        RenderSettings.IMAGE_FILE_FORMAT: "TIFF",
        **{getattr(RenderSettings, f"IMAGE_COLOR_{name.upper()}"): value for name, value in named.items()},
    }


@pytest.mark.parametrize("named, height, way_out", [
    ({"depth": "16"}, 35666, "PNG, 8 bits"),
    ({"depth": "16", "mode": "RGBA"}, 26750, "PNG, 8 bits"),
    ({"depth": "16", "mode": ["RGBA"]}, 35666, "PNG, 8 bits"),
    ({"depth": "16", "mode": "RGB"}, 35666, "PNG, 8 bits"),
    ({"depth": "16", "mode": "BW"}, 53500, "PNG"),
    ({"depth": "8"}, 53500, "PNG"),
    ({}, 53500, "PNG"),
], ids=["16", "16-rgba", "16-unusable-mode", "16-rgb", "16-grey", "8", "depth-of-the-scene"])
def test_a_tiff_is_limited_by_its_bytes_a_pixel(named, height, way_out):
    """#951: a 16-bit TIFF was counted at 4 bytes a pixel, so the join failed once every tile was rendered."""
    validate_tiled_render(20000, height, _tiff(**named), (8, 8))

    with pytest.raises(serializers.ValidationError) as failure:
        validate_tiled_render(20000, height + 1, _tiff(**named), (8, 8))

    assert failure.value.detail == [f"The picture is too large for a TIFF file; choose {way_out} or a smaller size."]


def test_16_bits_change_no_limit_of_a_png():
    """#951: only a TIFF has the 4 GiB limit."""
    check_tile_limits((65536, 32768), (8, 4), "PNG", "16", "RGBA")


@pytest.mark.parametrize("channels, height", [(4, 26750), (3, 35666)], ids=["rgba", "rgb"])
def test_the_writer_takes_the_largest_16_bit_tiff_that_is_allowed(channels, height):
    """#951: with the longest colour profile too; a few more rows are refused by the join itself."""
    def writer(rows):
        alpha = UNASSOCIATED if channels == 4 else 0
        return TiffWriter(io.BytesIO(), (20000, rows), channels, alpha, False, bytes(MAX_PROFILE))

    writer(height)
    with pytest.raises(AssemblyError):
        writer(height + 150)
