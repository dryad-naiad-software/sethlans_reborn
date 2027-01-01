# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Joining 16-bit tiles in full 16 bits (#663).

Pillow keeps only 8 bits of a 16-bit colour sample.  Each tile is therefore
decoded twice with another rawmode in ``image.tile``, once for the high and
once for the low byte of every sample.  That is not a documented promise of
Pillow, so only the codecs and rawmodes named here are accepted.  Grey
pictures (``I;16*``) hold the whole sample and are decoded once.
"""

import sys
from contextlib import closing

from PIL import Image

from .colour_tags import icc_for, png_tags
from .parent_status_rules import AssemblyError
from .picture_writers import PngWriter, STRIP, TiffWriter
from .tile_images import read_tile
from .tile_kind import ASSOCIATED

DIFFERENT_TILES = "The tiles differ in bit depth or channels, so they cannot be put together."
UNSUPPORTED_TILES = "The tiles are 16-bit images of a kind the manager cannot put together."
UNSUPPORTED_OUTPUT = "The output format cannot hold these 16-bit tiles without loss; choose PNG or TIFF."
UNKNOWN_DECODER = "The manager's image library cannot read all 16 bits of these tiles."

_NATIVE_IS_LITTLE = sys.byteorder == 'little'
# The rawmode suffix that keeps the other byte of each sample than the given one.
_OTHER = {'16B': '16L', '16L': '16B', '16N': '16B' if _NATIVE_IS_LITTLE else '16L'}
_CODECS = {'zip', 'libtiff', 'raw'}
_GREY_BIG_ENDIAN = {'I;16': False, 'I;16L': False, 'I;16B': True, 'I;16N': not _NATIVE_IS_LITTLE}


def _rawmodes(image, change):
    """Replace the rawmode of every part of ``image`` with ``change(rawmode)`` before it loads."""
    parts = []
    for part in image.tile:
        codec, args = part[0], part[3]
        if codec not in _CODECS:
            raise AssemblyError(UNKNOWN_DECODER)
        rawmode = args if isinstance(args, str) else args[0]
        new = change(rawmode)
        parts.append(part._replace(args=new if isinstance(args, str) else (new, *args[1:])))
    if not parts:
        raise AssemblyError(UNKNOWN_DECODER)
    image.tile = parts


def _colour_rawmode(rawmode, low):
    """The rawmode for the high byte (Pillow's own) or the low one; never un-premultiplying."""
    base, _, suffix = rawmode.partition(';')
    if base not in ('RGB', 'RGBA', 'RGBa') or suffix not in _OTHER:
        raise AssemblyError(UNKNOWN_DECODER)
    return f"{base.upper()};{_OTHER[suffix] if low else suffix}"


def _grey_rawmode(rawmode):
    if rawmode not in _GREY_BIG_ENDIAN:
        raise AssemblyError(UNKNOWN_DECODER)
    return rawmode


class _Samples:
    """One decoded tile, giving the high and low bytes of its rows."""

    def __init__(self, path, position, edges, grey):
        def read(change):
            return read_tile(path, position, edges, prepare=lambda image: _rawmodes(image, change))

        self.low = None
        if grey:
            self.high = read(_grey_rawmode)
            if self.high.mode not in _GREY_BIG_ENDIAN:
                raise AssemblyError(UNKNOWN_DECODER)
        else:
            self.high = read(lambda rawmode: _colour_rawmode(rawmode, False))
            try:
                self.low = read(lambda rawmode: _colour_rawmode(rawmode, True))
            except BaseException:
                self.high.close()
                raise

    def close(self):
        """Free the pixels, and the file where Pillow keeps it open (more than one page, or mapped)."""
        self.high.close()
        if self.low is not None:
            self.low.close()

    def rows(self, top, bottom):
        """``(high bytes, low bytes)`` of the samples in rows ``top`` to ``bottom``."""
        box = (0, top, self.high.width, bottom)
        data = self.high.crop(box).tobytes()
        if self.low is not None:
            return data, self.low.crop(box).tobytes()
        if _GREY_BIG_ENDIAN[self.high.mode]:
            return data[0::2], data[1::2]
        return data[1::2], data[0::2]


def _paste(band, left, samples, big_endian):
    """Write a tile's samples into the band of raw bytes, ``STRIP`` rows at a time."""
    for top in range(0, band.height, STRIP):
        bottom = min(top + STRIP, band.height)
        high, low = samples.rows(top, bottom)
        data = bytearray(2 * len(high))
        data[0::2], data[1::2] = (high, low) if big_endian else (low, high)
        band.paste(Image.frombytes('L', (len(data) // (bottom - top), bottom - top), data), (left, top))


def check_layout(kinds, pillow_format):
    """AssemblyError unless all tiles are the same kind of 16-bit file and the output can hold it."""
    if len({kind.layout for kind in kinds}) > 1:
        raise AssemblyError(DIFFERENT_TILES)
    first = kinds[0]
    if not first.channels:
        raise AssemblyError(UNSUPPORTED_TILES)
    if not (pillow_format == 'TIFF' or (pillow_format == 'PNG' and first.alpha != ASSOCIATED)):
        raise AssemblyError(UNSUPPORTED_OUTPUT)


def _writer(pillow_format, size, kind, out):
    grey = kind.channels == 1
    if pillow_format == 'TIFF':
        return TiffWriter(out, size, kind.channels, kind.alpha, kind.compressed, icc_for(kind, grey))
    return PngWriter(out, size, kind.channels, png_tags(kind, {1: 0, 3: 2, 4: 6}[kind.channels]))


def _row_of_tiles(placed, edges, row, channels, big_endian):
    """The raw bytes of the tiles of ``row`` side by side, as a band for the writers."""
    edges_x, edges_y = edges
    pixel = channels * 2
    band = Image.new('L', (edges_x[-1] * pixel, edges_y[row + 1] - edges_y[row]))
    for path, position in placed:
        if position[1] == row:
            with closing(_Samples(path, position, edges, channels == 1)) as samples:
                _paste(band, edges_x[position[0]] * pixel, samples, big_endian)
    return band


def join_deep(placed, kinds, edges, pillow_format, out):
    """Write the joined 16-bit picture to the file ``out``.

    Args:
        placed: ``(tile path, (x, y))`` pairs; tile row 0 is the bottom one.
        kinds: the ``TileKind`` of each, in the same order; the first gives the colour tags.
        edges: ``(x edges, y edges)`` in pixels.
        pillow_format: ``'PNG'`` or ``'TIFF'``; other formats are refused.
        out: a binary file to write to.
    """
    try:
        check_layout(kinds, pillow_format)
    except AssemblyError:
        # An unusable tile is reported as such first, as a requeue judges it (#642).
        for path, position in placed:
            read_tile(path, position, edges).close()
        raise
    channels = kinds[0].channels
    writer = _writer(pillow_format, (edges[0][-1], edges[1][-1]), kinds[0], out)
    for row in reversed(range(len(edges[1]) - 1)):  # the picture's top row first
        # Not kept in a variable: the next row of tiles needs its room.
        writer.add_rows(_row_of_tiles(placed, edges, row, channels, writer.big_endian))
    writer.finish()
