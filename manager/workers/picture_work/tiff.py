# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How much work a TIFF may cause (#891, #896).

A TIFF has a *directory*: a list of entries, each with a value or the place and the length of a list of values.
Pillow reads it in Python when it opens the file, and the directories of camera data it names (EXIF, GPS) when it
reads the pixels.  Only the first picture of a file is ever read, so only its directories count, not the number of
pictures.

* **Entries.**  Programs write 10 to 60.  The TIFF library itself takes no directory of more than 4096.
* **Values.**  Every number becomes a Python object.  The longest usual lists are the places and the lengths of the
  parts of the picture, and a transfer curve of 3 x 65536.
* **Parts** (strips or tiles): at most one for each row of the picture, or a tile of 64 x 64.  They may not cover
  the picture again and again either.
* **JPEG data** has scans in every part (see ``jpeg``).  Blender does not write it.
"""

import os
import struct

from .limits import METADATA_BYTES

MAGIC = (b'II\x2a\0', b'MM\0\x2a', b'II\0\x2a', b'MM\x2a\0', b'II\x2b\0', b'MM\0\x2b')
MAX_ENTRIES = 4096
MAX_NUMBERS = 500_000
MAX_PARTS = 100_000
MAX_DIRECTORIES = 8  # the usual ones are the picture's own, EXIF, GPS and one more
MAX_COVERS = 2  # how often the parts may cover the whole picture

_PARTS = {273, 324}  # places of the strips, of the tiles
_DIRECTORIES = {34665, 34853, 40965}  # EXIF, GPS, interoperability
_PLAIN_BYTES = {1, 2, 7}  # bytes, text, anything else
# The types of number Pillow reads (it leaves out entries of any other type), the whole ones with their format.
_WHOLE = {3: 'H', 4: 'L', 8: 'h', 9: 'l', 13: 'L', 16: 'Q'}
_NUMBERS = {*_WHOLE, 5, 6, 10, 11, 12}

TOO_MUCH = "the TIFF has far too much beside its picture"


class _Reader:
    """Goes through the directories of one file, reading none of the lists they name."""

    def __init__(self, file):
        file.seek(0)
        head = file.read(16)
        self.file = file
        self.order = '<' if head[:2] == b'II' else '>'
        self.big = head[2] == 43  # the longer kind, as Pillow decides it
        self.count = struct.Struct(self.order + ('Q' if self.big else 'H'))
        self.entry = struct.Struct(self.order + ('HHQ8s' if self.big else 'HHL4s'))
        self.waiting = [*struct.unpack_from(self.order + ('8xQ' if self.big else '4xL'), head)]
        self.numbers = self.bytes = 0

    def refusal(self):
        for _step in range(MAX_DIRECTORIES):
            if not self.waiting:
                return None
            reason = self._directory(self.waiting.pop())
            if reason:
                return reason
        return TOO_MUCH if self.waiting else None

    def _directory(self, place):
        if place >= 2 ** 63:
            return None  # the reader cannot go there either
        self.file.seek(place)
        head = self.file.read(self.count.size)
        if len(head) < self.count.size:
            return None
        entries, = self.count.unpack(head)
        if entries > MAX_ENTRIES:
            return TOO_MUCH
        data = self.file.read(entries * self.entry.size)
        whole = len(data) // self.entry.size * self.entry.size
        return next(filter(None, (self._entry(*one) for one in self.entry.iter_unpack(data[:whole]))), None)

    def _entry(self, tag, kind, count, value):
        if kind in _PLAIN_BYTES:
            self.bytes += count
        elif kind in _NUMBERS:
            self.numbers += count
        if tag in _PARTS and count > MAX_PARTS:
            return "the TIFF is cut into far too many pieces"
        if self.numbers > MAX_NUMBERS or self.bytes > METADATA_BYTES or tag in _DIRECTORIES and count > 1:
            return TOO_MUCH
        if tag in _DIRECTORIES and count and kind in _WHOLE:
            self.waiting.append(max(0, struct.unpack_from(self.order + _WHOLE[kind], value)[0]))
        return None


def refusal(file):
    """Why Pillow must not open the TIFF ``file``, or ``None``; reads its directories, at most 80 KiB each."""
    if file.seek(0, os.SEEK_END) < 16:
        return None  # not a TIFF; the reader says so
    return _Reader(file).refusal()


def pixels_refusal(image):
    """Why the pixels of the opened TIFF ``image`` must not be read, or ``None``."""
    if 'jpeg' in str(image.info.get('compression')):
        return "the TIFF holds JPEG data"
    covered = sum((right - left) * (bottom - top) for left, top, right, bottom in (part[1] for part in image.tile))
    if covered > MAX_COVERS * len(image.getbands()) * image.size[0] * image.size[1]:
        return "the parts of the TIFF cover its picture again and again"
    return None
