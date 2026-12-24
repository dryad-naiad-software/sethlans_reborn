# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
16-bit tiles are joined with every sample intact (#663).

These tests decode real files through Pillow's rawmodes, which Pillow does not
promise to keep: they fail when an update changes how it reads them.
"""
import hashlib
from pathlib import Path

import pytest

from tests._tiles16_files import (
    crop, read_png, read_tiff, samples, settings, tile_job, write_png, write_tiff,
)
from workers import tiling
from workers.image_assembler import _stitch_tiles

ASSETS = Path(__file__).resolve().parents[2] / "assets" / "tiles16"
SIZE, COUNTS = (7, 8), (2, 3)  # uneven tiles

# Tile file options and the output format.
CASES = {
    "png-grey": (1, None, "PNG"),
    "png-rgb": (3, None, "PNG"),
    "png-rgba": (4, None, "PNG"),
    "png-to-tiff": (4, None, "TIFF"),
    "tiff-grey-none": (1, {"compression": 1}, "TIFF"),
    "tiff-grey-deflate-big-endian": (1, {"compression": 8, "order": ">"}, "TIFF"),
    "tiff-grey-to-png": (1, {"compression": 8}, "PNG"),
    "tiff-rgb-none-big-endian": (3, {"compression": 1, "order": ">"}, "TIFF"),
    "tiff-rgb-deflate": (3, {"compression": 8}, "TIFF"),
    "tiff-rgba-none-associated": (4, {"compression": 1, "alpha": 1}, "TIFF"),
    "tiff-rgba-deflate-associated": (4, {"compression": 8, "alpha": 1}, "TIFF"),
    "tiff-rgba-deflate-big-endian-associated": (4, {"compression": 8, "alpha": 1, "order": ">"}, "TIFF"),
    "tiff-rgba-to-png": (4, {"compression": 8, "alpha": 2}, "PNG"),
}


def _tiles(tmp_path, picture, channels, tiff):
    edges_x, edges_y = tiling.tile_edges(SIZE[0], COUNTS[0]), tiling.tile_edges(SIZE[1], COUNTS[1])
    jobs = []
    for y in range(COUNTS[1]):
        for x in range(COUNTS[0]):
            top, bottom = SIZE[1] - edges_y[y + 1], SIZE[1] - edges_y[y]
            width = edges_x[x + 1] - edges_x[x]
            data = crop(picture, SIZE[0], channels, edges_x[x], edges_x[x + 1], top, bottom)
            path = tmp_path / f"tile_{y}_{x}"
            if tiff is None:
                write_png(path, width, bottom - top, channels, data)
            else:
                write_tiff(path, width, bottom - top, channels, data, **tiff)
            jobs.append(tile_job((x, y), path))
    return jobs


@pytest.mark.parametrize("channels, tiff, output", CASES.values(), ids=CASES.keys())
def test_uneven_tiles_join_into_exactly_the_picture(tmp_path, channels, tiff, output):
    """#663: every 16-bit sample is where it was, low bytes and colour under alpha 0 included."""
    picture = bytearray(samples(*SIZE, channels))
    if channels == 4:
        picture[6:8] = bytes(2)  # the first pixel: alpha 0, colour kept

    data, _ = _stitch_tiles(_tiles(tmp_path, bytes(picture), channels, tiff), SIZE, COUNTS, settings(output))

    if output == "PNG":
        width, height, found, depth, interlace, filters, joined = read_png(data)
        assert (depth, interlace, filters) == (16, 0, {2})  # filter Up on every row
    else:
        width, height, found, joined, tags = read_tiff(data)
        compressed = tiff is None or tiff["compression"] != 1
        assert (data[:2], tags[259]) == (b"II", (8,) if compressed else (1,))
        assert tags.get(338) == ({1: (1,), 2: (2,)}[(tiff or {}).get("alpha", 2)] if channels == 4 else None)
    assert (width, height, found) == (*SIZE, channels)
    assert joined == bytes(picture)


@pytest.mark.parametrize("output", ["PNG", "TIFF"])
def test_strips_and_tile_rows_that_do_not_line_up(tmp_path, mocker, output):
    """#663: rows are handled in strips that cross tile rows; the filter carries the row above over."""
    mocker.patch("workers.picture_writers.STRIP", 2)
    mocker.patch("workers.deep_join.STRIP", 2)
    picture = samples(*SIZE, 3)

    data, _ = _stitch_tiles(_tiles(tmp_path, picture, 3, None), SIZE, COUNTS, settings(output))

    assert (read_png(data)[6] if output == "PNG" else read_tiff(data)[3]) == picture


# SHA-256 of each file's samples (big-endian) as FFmpeg reads them: a decoder that is not Pillow.
# The files are 16x12 renders of Blender 5.2; the TIFF files hold associated alpha.
BLENDER_FILES = {
    "grey16_packbits.tif": (1, "5c9043f8798729f37e1540a51be2d21508c66d252d3c658ec3aff4f6c1302bde"),
    "rgb16_lzw.tif": (3, "926b2e8e69399850e2232443f6c607bdff6ea0afcddb101509b558bde4c094f6"),
    "rgb16_pq.png": (3, "913b9a330811403243417ca227f055b5c47ac9b9086063ff8b7ea5557abd9a4c"),
    "rgba16_deflate.tif": (4, "d5984d02403d63b2fe38c9219450690a918779054d24243b43aa21df4635c36f"),
    "rgba16_none.tif": (4, "d5984d02403d63b2fe38c9219450690a918779054d24243b43aa21df4635c36f"),
    "rgba16_p3.png": (4, "2fe73dc9ba5f0bcfd4f7ed23ad573b70ca6f4107c85925b21a8a0d6187168776"),
    "rgba16_p3.tif": (4, "bba4260c2d75624d24648691beca400d31b5e38679f39dd3009f261c3dea5fb0"),
}


@pytest.mark.parametrize("name", BLENDER_FILES)
def test_blender_files_keep_every_sample(name):
    """#663: LZW, Deflate with predictor, PackBits, no compression and PNG, as Blender writes them."""
    channels, digest = BLENDER_FILES[name]
    output = "PNG" if name.endswith(".png") else "TIFF"

    data, _ = _stitch_tiles([tile_job((0, 0), ASSETS / name)], (16, 12), (1, 1), settings(output))

    joined = read_png(data)[6] if output == "PNG" else read_tiff(data)[3]
    assert hashlib.sha256(joined).hexdigest() == digest
    assert len(joined) == 16 * 12 * channels * 2
