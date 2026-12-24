# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The joined picture carries its tiles' colour tags and nothing else of their
metadata (#678).
"""
import io
import zlib
from pathlib import Path

import pytest
from PIL import Image

from tests._tiles16_files import png_chunks, read_tiff, samples, settings, tiff_tags, tile_job, write_png, write_tiff
from workers.image_assembler import _stitch_tiles

ASSETS = Path(__file__).resolve().parents[2] / "assets" / "tiles16"
COLOUR = [b"cICP", b"iCCP", b"sRGB", b"gAMA", b"cHRM"]


def _join(path, output, size=(16, 12)):
    return _stitch_tiles([tile_job((0, 0), path)], size, (1, 1), settings(output))[0]


def _profile():
    """The Display P3 profile Blender wrote into its TIFF."""
    return tiff_tags((ASSETS / "rgba16_p3.tif").read_bytes())[34675]


@pytest.mark.parametrize("name, expected", [("rgba16_p3.png", COLOUR), ("rgb16_pq.png", [n for n in COLOUR if n != b"iCCP"])])
def test_a_png_takes_the_colour_chunks_as_they_are(name, expected):
    """#678: cICP and iCCP before sRGB, before the first IDAT; no text, EXIF or other chunk."""
    tile = dict(png_chunks((ASSETS / name).read_bytes()))

    chunks = png_chunks(_join(ASSETS / name, "PNG"))

    names = [chunk_name for chunk_name, _ in chunks]
    assert names[:len(expected) + 1] == [b"IHDR", *expected]
    assert set(names[len(expected) + 1:]) == {b"IDAT", b"IEND"}
    assert all(dict(chunks)[chunk_name] == tile[chunk_name] for chunk_name in expected)


def test_a_tiff_takes_the_profile():
    """#678: Display P3 in a TIFF stays in the joined TIFF."""
    tags = read_tiff(_join(ASSETS / "rgba16_p3.tif", "TIFF"))[4]

    assert tags[34675] == _profile()
    assert not {270, 305, 306, 700, 34665} & set(tags)


def test_a_png_from_tiff_tiles_gets_the_profile_as_a_chunk(tmp_path):
    """#678: unassociated TIFF tiles joined into a PNG keep their profile."""
    tile = write_tiff(tmp_path / "tile", 4, 4, 3, samples(4, 4, 3), icc=_profile())

    chunks = dict(png_chunks(_join(tile, "PNG", (4, 4))))

    assert zlib.decompress(chunks[b"iCCP"].split(b"\0", 1)[1][1:]) == _profile()


@pytest.mark.parametrize("output, channels", [("PNG", 3), ("PNG", 4), ("TIFF", 3), ("JPEG", 3)])
def test_8_bit_pictures_keep_the_profile_and_nothing_else(tmp_path, output, channels):
    """#678: 8-bit tiles are joined as before, now with the profile; comments and EXIF stay behind."""
    path = tmp_path / "tile"
    exif = Image.Exif()
    exif[270] = "a scene file's name"
    if output == "PNG":
        write_png(path, 4, 4, channels, bytes(16 * channels), depth=8, chunks=[
            (b"cICP", bytes([12, 13, 0, 1])), (b"iCCP", b"p3\0\0" + zlib.compress(_profile())),
            (b"tEXt", b"File\0scene.blend"), (b"eXIf", exif.tobytes()),
        ])
    else:
        Image.new("RGB", (4, 4)).save(path, output, icc_profile=_profile(), exif=exif.tobytes())

    data = _join(path, output, (4, 4))

    with Image.open(io.BytesIO(data)) as joined:
        assert joined.info["icc_profile"] == _profile()
        assert joined.mode == ("RGB" if output == "JPEG" else "RGBA")
        assert not joined.getexif().get(270)
    assert b"scene.blend" not in data and b"a scene file" not in data
    if output == "PNG":
        names = [name for name, _ in png_chunks(data)]
        assert names[:3] == [b"IHDR", b"cICP", b"iCCP"]
        assert b"tEXt" not in names and b"eXIf" not in names


@pytest.mark.parametrize("output", ["PNG", "TIFF"])
def test_a_grey_profile_is_left_out_of_a_colour_picture(tmp_path, output):
    """#678: 8-bit grey tiles become an RGBA picture, which a grey profile cannot describe."""
    grey = bytearray(_profile())
    grey[16:20] = b"GRAY"
    path = tmp_path / "tile"
    write_png(path, 4, 4, 1, bytes(16), depth=8, chunks=[
        (b"iCCP", b"g\0\0" + zlib.compress(bytes(grey))), (b"sBIT", b"\x08"), (b"gAMA", (45455).to_bytes(4, "big")),
    ])

    data = _join(path, output, (4, 4))

    with Image.open(io.BytesIO(data)) as joined:
        assert "icc_profile" not in joined.info
    if output == "PNG":
        names = [name for name, _ in png_chunks(data)]
        assert b"gAMA" in names and b"sBIT" not in names


def test_a_profile_tag_that_is_no_profile_is_left_out(tmp_path):
    """#678: a damaged tag must not fail a picture whose tiles are fine."""
    tile = write_tiff(tmp_path / "tile", 4, 4, 3, samples(4, 4, 3), tags={34675: (3, [1])})

    pixels, tags = read_tiff(_join(tile, "TIFF", (4, 4)))[3:]

    assert pixels == samples(4, 4, 3)
    assert 34675 not in tags


def test_a_colour_chunk_of_a_wrong_length_is_left_out(tmp_path):
    """#678: only colour tags are copied, not whatever a file holds under their name."""
    chunks = [(b"sBIT", bytes(5)), (b"gAMA", (45455).to_bytes(4, "big"))]
    tile = write_png(tmp_path / "tile", 4, 4, 3, samples(4, 4, 3), chunks=chunks)

    names = {name for name, _ in png_chunks(_join(tile, "PNG", (4, 4)))}

    assert names == {b"IHDR", b"gAMA", b"IDAT", b"IEND"}
