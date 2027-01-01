# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""16-bit tiles that cannot be joined without loss are refused with a plain reason (#663)."""
import io
from collections import namedtuple
from types import SimpleNamespace

import pytest

from tests._tiles16_files import samples, settings, tile_job, write_png, write_tiff
from workers import deep_join, picture_writers
from workers.image_assembler import _stitch_tiles
from workers.parent_status_rules import AssemblyError

Part = namedtuple("Part", "codec_name extents offset args")


def _png(channels, depth=16):
    def write(path):
        data = samples(4, 4, channels) if depth == 16 else bytes(16 * channels)
        write_png(path, 4, 4, channels, data, depth=depth)
    return write


def _tiff(channels=3, **options):
    return lambda path: write_tiff(path, 4, 4, channels, samples(4, 4, channels), **options)


def _join(tmp_path, writers, output="PNG"):
    jobs = []
    for x, write in enumerate(writers):
        path = tmp_path / f"tile{x}"
        write(path)
        jobs.append(tile_job((x, 0), path))
    return _stitch_tiles(jobs, (4 * len(writers), 4), (len(writers), 1), settings(output))


REFUSED = {
    "mixed-depth": ([_png(3), _png(3, 8)], "PNG", deep_join.DIFFERENT_TILES),
    "mixed-depth-8-first": ([_png(3, 8), _png(3)], "PNG", deep_join.DIFFERENT_TILES),
    "mixed-channels": ([_png(3), _png(4)], "PNG", deep_join.DIFFERENT_TILES),
    "mixed-alpha": ([_tiff(4, alpha=1), _tiff(4, alpha=2)], "TIFF", deep_join.DIFFERENT_TILES),
    "grey-with-alpha": ([_png(2)], "PNG", deep_join.UNSUPPORTED_TILES),
    "rotated": ([_tiff(tags={274: (3, [3])})], "TIFF", deep_join.UNSUPPORTED_TILES),
    "white-is-zero": ([_tiff(1, tags={262: (3, [0])})], "TIFF", deep_join.UNSUPPORTED_TILES),
    "associated-to-png": ([_tiff(4, alpha=1)], "PNG", deep_join.UNSUPPORTED_OUTPUT),
    "jpeg-output": ([_png(3)], "JPEG", deep_join.UNSUPPORTED_OUTPUT),
    "bmp-output": ([_png(1)], "BMP", deep_join.UNSUPPORTED_OUTPUT),
    "targa-output": ([_png(3)], "TARGA", deep_join.UNSUPPORTED_OUTPUT),
}


@pytest.mark.parametrize("writers, output, reason", REFUSED.values(), ids=REFUSED.keys())
def test_tiles_that_cannot_be_joined_without_loss(tmp_path, writers, output, reason):
    """#663: no silent fall back to 8 bits."""
    with pytest.raises(AssemblyError) as failure:
        _join(tmp_path, writers, output)

    assert str(failure.value) == reason


@pytest.mark.parametrize("first_depth", [16, 8], ids=["all-16-bit", "mixed"])
def test_a_truncated_tile_is_reported_as_read_tile_does(tmp_path, first_depth):
    """#663, #642: the judgement and its words are the requeue's own, before any complaint about the layout."""
    def truncated(path):
        _png(3)(path)
        path.write_bytes(path.read_bytes()[:-40])

    with pytest.raises(AssemblyError, match=r"^The image of tile 0, 1 could not be read\.$"):
        _join(tmp_path, [_png(3, first_depth), truncated])


def test_a_tile_whose_reader_fails_with_another_error_is_unreadable(tmp_path):
    """#663, #642: Pillow raises a TypeError for this XMP tag; a requeue must render the tile again."""
    with pytest.raises(AssemblyError, match=r"^The image of tile 0, 0 could not be read\.$"):
        _join(tmp_path, [_tiff(tags={700: (3, [1])})], "TIFF")


def test_a_tiff_over_4_gib_is_refused_before_anything_is_allocated():
    """#663: 64k x 64k RGBA without compression is 32 GiB; the size alone says so."""
    with pytest.raises(AssemblyError, match="too large for a TIFF"):
        picture_writers.TiffWriter(io.BytesIO(), (65536, 65536), 4, 2, False, None)


def test_a_compressed_tiff_over_the_limit_is_refused(tmp_path, mocker):
    """#663: the compressed size is only known while writing."""
    mocker.patch.object(picture_writers, "TIFF_LIMIT", 60)

    with pytest.raises(AssemblyError, match="too large for a TIFF"):
        _join(tmp_path, [_tiff(compression=8)], "TIFF")


@pytest.mark.parametrize("parts", [
    [Part("zstd", (0, 0, 1, 1), 0, "RGB;16B")],
    [Part("zip", (0, 0, 1, 1), 0, "RGB;32B")],
    [Part("zip", (0, 0, 1, 1), 0, "CMYK;16B")],
    [],
], ids=["codec", "suffix", "bands", "no-parts"])
def test_an_unknown_decoder_is_an_error_not_wrong_pixels(parts):
    """#663: the join leans on Pillow behaviour it does not promise."""
    with pytest.raises(AssemblyError) as failure:
        deep_join._rawmodes(SimpleNamespace(tile=parts), lambda mode: deep_join._colour_rawmode(mode, True))

    assert str(failure.value) == deep_join.UNKNOWN_DECODER
