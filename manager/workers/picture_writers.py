# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Writers for 16-bit PNG and 16-bit or 8-bit TIFF pictures, fed one band of rows at a time (#663).

A band of a 16-bit picture is an ``L`` image holding the raw bytes of its
rows: ``width * channels * 2`` wide, with the samples in the writer's byte
order (``big_endian``).  A band of an 8-bit TIFF is an ordinary image of
``channels`` bands.  What is written goes to the file ``out``, never to memory.
"""

import struct
import zlib

from PIL import Image, ImageChops

from .colour_tags import png_chunk
from .parent_status_rules import AssemblyError

STRIP = 64  # rows handled at once
ZLIB_LEVEL = 3
TIFF_LIMIT = 2 ** 32 - 1  # classic TIFF has 32-bit offsets
TOO_LARGE_FOR_TIFF = "The picture is too large for a TIFF file; choose PNG or a smaller size."

_SHORT, _LONG, _RATIONAL, _UNDEFINED = 3, 4, 5, 7


def _strips(band):
    """``(y0, the rows from y0)`` of a band, at most ``STRIP`` rows each."""
    for top in range(0, band.height, STRIP):
        yield top, band.crop((0, top, band.width, min(top + STRIP, band.height)))


class PngWriter:
    """A 16-bit PNG, not interlaced, filter Up on every row."""

    big_endian = True
    bottom_up = False

    def __init__(self, out, size, channels, tags, bits=16):
        header = struct.pack('>IIBBBBB', size[0], size[1], bits, {1: 0, 3: 2, 4: 6}[channels], 0, 0, 0)
        self._out = out
        self._out.write(b'\x89PNG\r\n\x1a\n' + png_chunk(b'IHDR', header) + tags)
        self._zlib = zlib.compressobj(ZLIB_LEVEL)
        self._last_row = None

    def add_rows(self, band):
        for top, rows in _strips(band):
            above = self._rows_above(band, top, rows.size)
            lines = Image.new('L', (band.width + 1, rows.height), 2)  # 2: the Up filter byte
            lines.paste(ImageChops.subtract_modulo(rows, above), (1, 0))
            self._idat(self._zlib.compress(lines.tobytes()))
        self._last_row = band.crop((0, band.height - 1, band.width, band.height))

    def _rows_above(self, band, top, size):
        """The row above each row of the strip at ``top``; zeros above the picture's first row."""
        width, height = size
        if top:
            return band.crop((0, top - 1, width, top - 1 + height))
        above = Image.new('L', size)
        if self._last_row is not None:
            above.paste(self._last_row, (0, 0))
        if height > 1:
            above.paste(band.crop((0, 0, width, height - 1)), (0, 1))
        return above

    def _idat(self, data):
        if data:
            self._out.write(png_chunk(b'IDAT', data))

    def finish(self):
        self._idat(self._zlib.flush())
        self._out.write(png_chunk(b'IEND', b''))


class TiffWriter:
    """A little-endian TIFF in strips: not compressed, or Deflate without a predictor.

    Raises:
        AssemblyError: the file would pass classic TIFF's 4 GiB; for a file
            without compression already here, before anything is allocated.
    """

    big_endian = False
    bottom_up = False

    def __init__(self, out, size, channels, alpha, compressed, icc, bits=16):
        self._size, self._channels, self._alpha = size, channels, alpha
        self._compressed, self._icc, self._bits = compressed, icc, bits
        row = size[0] * channels * bits // 8
        strips = -(-size[1] // STRIP)
        if not compressed and row * size[1] + strips * 8 + len(icc or b'') + 512 > TIFF_LIMIT:
            raise AssemblyError(TOO_LARGE_FOR_TIFF)
        self._strip_bytes = row * STRIP
        self._pending = bytearray()
        self._offsets, self._counts = [], []
        self._out = out
        self._out.write(b'II*\0\0\0\0\0')  # the directory's offset is filled in at the end

    def add_rows(self, band):
        for _top, rows in _strips(band):
            self._pending += rows.tobytes()
            if len(self._pending) >= self._strip_bytes:
                self._strip(bytes(self._pending[:self._strip_bytes]))
                del self._pending[:self._strip_bytes]

    def _strip(self, data):
        if self._compressed:
            data = zlib.compress(data, ZLIB_LEVEL)
        self._offsets.append(self._out.tell())
        self._counts.append(len(data))
        self._write(data)

    def _write(self, data):
        if self._out.tell() + len(data) > TIFF_LIMIT:
            raise AssemblyError(TOO_LARGE_FOR_TIFF)
        self._out.write(data)

    def _entries(self):
        """The directory's ``(tag, type, values)``, in ascending tag order."""
        width, height = self._size
        entries = [
            (256, _LONG, [width]), (257, _LONG, [height]), (258, _SHORT, [self._bits] * self._channels),
            (259, _SHORT, [8 if self._compressed else 1]), (262, _SHORT, [1 if self._channels == 1 else 2]),
            (273, _LONG, self._offsets), (277, _SHORT, [self._channels]), (278, _LONG, [STRIP]),
            (279, _LONG, self._counts), (282, _RATIONAL, [72, 1]), (283, _RATIONAL, [72, 1]),
            (284, _SHORT, [1]), (296, _SHORT, [2]),
        ]
        if self._alpha:
            entries.append((338, _SHORT, [self._alpha]))
        if self._icc:
            entries.append((34675, _UNDEFINED, self._icc))
        return entries

    def _field(self, tag, kind, values):
        """One 12-byte directory entry; values over 4 bytes are written before the directory."""
        if kind == _UNDEFINED:
            data, count = bytes(values), len(values)
        else:
            data = struct.pack(f"<{len(values)}{'H' if kind == _SHORT else 'I'}", *values)
            count = len(values) // 2 if kind == _RATIONAL else len(values)
        if len(data) > 4:
            offset = self._out.tell()
            self._write(data + b'\0' * (len(data) % 2))
            data = struct.pack('<I', offset)
        return struct.pack('<HHI', tag, kind, count) + data.ljust(4, b'\0')

    def finish(self):
        if self._pending:
            self._strip(bytes(self._pending))
        if self._out.tell() % 2:
            self._write(b'\0')
        fields = [self._field(*entry) for entry in self._entries()]
        directory = self._out.tell()
        self._write(struct.pack('<H', len(fields)) + b''.join(fields) + b'\0\0\0\0')
        self._out.seek(4)
        self._out.write(struct.pack('<I', directory))
