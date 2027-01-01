# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A tiled picture too large for the manager to put together is refused when it is created, with a plain reason."""
import pytest
from rest_framework import serializers

from workers.constants import RenderSettings
from workers.serializers.validation_utils import validate_tiled_render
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
