# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""8-bit tiles are joined a row of tiles at a time: the same picture as Pillow makes of the whole, with little memory."""
import io
import random
import zlib

import pytest
from PIL import Image

from tests._tiles16_files import join_tiles, png_chunks, read_png, settings, tile_job
from workers import plain_join, tiling
from workers.parent_status_rules import AssemblyError
from workers.tile_images import read_tile

SIZE, COUNTS = (23, 19), (2, 3)  # uneven tiles; 23 px need filling bytes in a BMP
OUTPUTS = {"PNG": "PNG", "TIFF": "TIFF", "BMP": "BMP", "TARGA": "TGA", "JPEG": "JPEG"}


def _picture(mode):
    """A random picture of ``mode``, with transparent pixels that keep their colour."""
    bands = len(Image.new(mode, (1, 1)).getbands())
    picture = Image.frombytes(mode, SIZE, random.Random(mode).randbytes(SIZE[0] * SIZE[1] * bands))
    if mode == "P":
        picture.putpalette(random.Random(7).randbytes(768))
    return picture


def _tiles(tmp_path, picture, tile_format="PNG", **options):
    edges_x, edges_y = tiling.tile_edges(SIZE[0], COUNTS[0]), tiling.tile_edges(SIZE[1], COUNTS[1])
    jobs = []
    for y in range(COUNTS[1]):
        for x in range(COUNTS[0]):
            path = tmp_path / f"tile_{y}_{x}"
            box = (edges_x[x], SIZE[1] - edges_y[y + 1], edges_x[x + 1], SIZE[1] - edges_y[y])
            picture.crop(box).save(path, tile_format, **options)
            jobs.append(tile_job((x, y), path))
    return jobs


def _whole(picture, pillow_format):
    """The file Pillow writes of the whole picture."""
    options = {"quality": 90} if pillow_format == "JPEG" else {}
    buffer = io.BytesIO()
    picture.convert("RGB" if pillow_format in ("BMP", "JPEG") else "RGBA").save(buffer, pillow_format, **options)
    return buffer.getvalue()


def _pixels(data):
    with Image.open(io.BytesIO(data)) as image:
        return image.format, image.mode, image.size, image.tobytes()


@pytest.fixture
def _small_strips(mocker):
    """Strips of rows that do not line up with the rows of tiles."""
    mocker.patch("workers.picture_writers.STRIP", 4)
    mocker.patch("workers.plain_writers.STRIP", 4)


@pytest.mark.usefixtures("_small_strips")
@pytest.mark.parametrize("output", OUTPUTS)
@pytest.mark.parametrize("mode, options", [
    ("L", {}), ("LA", {}), ("RGB", {}), ("RGBA", {}), ("P", {}), ("P", {"transparency": 3}),
], ids=["grey", "grey-alpha", "rgb", "rgba", "palette", "palette-transparent"])
def test_the_joined_picture_is_what_pillow_makes_of_the_whole(tmp_path, mode, options, output):
    """Joining large pictures with little memory: every pixel, the mode and the format stay as they were."""
    picture = _picture(mode)
    jobs = _tiles(tmp_path, picture, **options)
    picture.info.update(options)
    expected = _whole(picture, OUTPUTS[output])

    data, _ = join_tiles(jobs, SIZE, COUNTS, settings(output))

    assert _pixels(data) == _pixels(expected)
    if output in ("BMP", "TARGA"):
        assert data == expected


@pytest.mark.usefixtures("_small_strips")
def test_a_png_keeps_pillows_filters(tmp_path):
    """Joining large pictures with little memory: the files do not grow, as each row has the filter it had."""
    picture = _picture("RGBA").resize(SIZE, box=(0, 0, 5, 5))  # smooth, so that the filters differ

    data, _ = join_tiles(_tiles(tmp_path, picture), SIZE, COUNTS, settings("PNG"))

    def packed_rows(png):
        return zlib.decompress(b"".join(body for name, body in png_chunks(png) if name == b"IDAT"))

    assert packed_rows(data) == packed_rows(_whole(picture, "PNG"))
    assert read_png(data)[3:5] == (8, 0) and len(read_png(data)[5]) > 1


@pytest.mark.parametrize("output", ["PNG", "TIFF", "BMP", "TARGA"])
def test_only_one_row_of_tiles_is_in_memory(tmp_path, mocker, output):
    """Joining large pictures with little memory: no image larger than a row of tiles is made."""
    jobs = _tiles(tmp_path, _picture("RGBA"))
    made = mocker.spy(plain_join.Image, "new")

    join_tiles(jobs, SIZE, COUNTS, settings(output))

    row_above = 1  # a PNG's filters look at it
    assert max(call.args[1][1] for call in made.call_args_list) <= -(-SIZE[1] // COUNTS[1]) + row_above


def test_a_tile_that_cannot_be_read_leaves_no_file(tmp_path, mocker):
    """Joining large pictures with little memory: the temporary file is closed, and so deleted, when a later row fails."""
    jobs = _tiles(tmp_path, _picture("RGB"))
    opened = mocker.patch("workers.image_assembler.tempfile.TemporaryFile", return_value=io.BytesIO())
    mocker.patch.object(plain_join, "read_tile", side_effect=[
        *(read_tile(job.output_file.path, (x, 2), _edges()) for x, job in enumerate(jobs[4:])),
        AssemblyError("The image of tile 1, 0 could not be read."),
    ])

    with pytest.raises(AssemblyError, match="tile 1, 0"):
        join_tiles(jobs, SIZE, COUNTS, settings("PNG"))

    assert opened.return_value.closed


def _edges():
    return tiling.tile_edges(SIZE[0], COUNTS[0]), tiling.tile_edges(SIZE[1], COUNTS[1])
