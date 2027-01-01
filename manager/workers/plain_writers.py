# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Writers for 8-bit pictures, fed one band of rows at a time.

A band is an ordinary ``RGB`` or ``RGBA`` image as wide as the picture.  The files are what Pillow writes of the
whole picture: the same bytes for BMP and Targa, the same filtered rows for PNG.  TIFF has its writer in
``picture_writers``, which also explains the 16-bit ones.
"""

import io
import struct
import zlib

from PIL import Image

from .picture_writers import PngWriter, STRIP

_BMP_HEADERS = 54
_BMP_PIXELS_PER_METRE = 3780  # 96 dpi
_TGA_FOOTER = bytes(8) + b'TRUEVISION-XFILE.\0'


def _filtered(image):
    """The rows of ``image`` as a PNG packs them, each with the filter Pillow finds best for it."""
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', compress_level=0)
    data = buffer.getbuffer()
    unpack, lines, at = zlib.decompressobj(), [], 8
    while at < len(data):
        length, name = struct.unpack_from('>I4s', data, at)
        if name == b'IDAT':
            lines.append(unpack.decompress(data[at + 8:at + 8 + length]))
        at += length + 12
    return b''.join(lines)


class PlainPngWriter(PngWriter):
    """An 8-bit PNG, not interlaced, with Pillow's own filters and its usual strength of compression."""

    def __init__(self, out, size, channels, tags):
        super().__init__(out, size, channels, tags, bits=8)
        self._zlib = zlib.compressobj(6, zlib.DEFLATED, zlib.MAX_WBITS, 9, zlib.Z_FILTERED)

    def add_rows(self, band):
        for top in range(0, band.height, STRIP):
            self._add_strip(band.crop((0, top, band.width, min(top + STRIP, band.height))))

    def _add_strip(self, rows):
        if self._last_row is None:
            lines = _filtered(rows)
        else:  # the filters look at the row above, so it goes along and its own line is dropped
            more = Image.new(rows.mode, (rows.width, rows.height + 1))
            more.paste(self._last_row, (0, 0))
            more.paste(rows, (0, 1))
            lines = memoryview(_filtered(more))[1 + rows.width * len(rows.getbands()):]
        self._idat(self._zlib.compress(lines))
        self._last_row = rows.crop((0, rows.height - 1, rows.width, rows.height))


class _BottomUpWriter:
    """Rows as they are, the lowest first: the bands come from the bottom of the picture to its top."""

    bottom_up = True

    def __init__(self, out, header, rawmode, stride, footer=b''):
        self._out, self._raw, self._footer = out, (rawmode, stride, -1), footer
        out.write(header)

    def add_rows(self, band):
        for bottom in range(band.height, 0, -STRIP):
            rows = band.crop((0, max(0, bottom - STRIP), band.width, bottom))
            self._out.write(rows.tobytes('raw', *self._raw))

    def finish(self):
        self._out.write(self._footer)


def bmp_writer(out, size):
    """A BMP of 24 bits, not compressed."""
    stride = (size[0] * 3 + 3) & ~3
    pixels = stride * size[1]
    header = struct.pack(
        '<2sIIIIIIHHIIIIII', b'BM', _BMP_HEADERS + pixels, 0, _BMP_HEADERS, 40, *size, 1, 24, 0, pixels,
        _BMP_PIXELS_PER_METRE, _BMP_PIXELS_PER_METRE, 0, 0,
    )
    return _BottomUpWriter(out, header, 'BGR', stride)


def tga_writer(out, size):
    """A Targa of 32 bits with transparency, not compressed."""
    header = struct.pack('<BBBHHBHHHHBB', 0, 0, 2, 0, 0, 0, 0, 0, *size, 32, 8)
    return _BottomUpWriter(out, header, 'BGRA', 0, _TGA_FOOTER)
