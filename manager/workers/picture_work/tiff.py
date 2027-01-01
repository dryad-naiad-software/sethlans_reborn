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
* **Parts** (strips or tiles): at most one for each row of the picture, or a tile of 64 x 64.  Together they may not
  cover the picture, or when they are packed read the file, again and again either.
* **The entries that say where the parts are and how they are packed** must be clear: Pillow leaves out an entry it
  cannot read, and sometimes those behind it, where the TIFF library, which unpacks the parts, goes on.  So each
  is there once, as whole numbers, for strips or for tiles, and no entry up to the last of them names data that the
  file does not hold.  One behind them may: some cameras and programs write a wrong length for their own notes.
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
MAX_COVERS = 2  # how often the parts may cover the whole picture, or the whole file when they are packed

_STRIPS, _TILES = {273, 279}, {324, 325}  # of each the places and the lengths
_PARTS, _LENGTHS = {273, 324}, {279, 325}
_ONCE = {259, *_STRIPS, *_TILES}  # 259: how the parts are packed
_DIRECTORIES = {34665, 34853, 40965}  # EXIF, GPS, interoperability
_PLAIN_BYTES = {1, 2, 7}  # bytes, text, anything else
# The types of number Pillow reads (it leaves out entries of any other type): the whole ones with their format, then
# the bytes of each, with fractions and decimal numbers.
_WHOLE = {3: 'H', 4: 'L', 6: 'b', 8: 'h', 9: 'l', 13: 'L', 16: 'Q'}
_NUMBERS = {3: 2, 4: 4, 6: 1, 8: 2, 9: 4, 13: 4, 16: 8, 5: 8, 10: 8, 11: 4, 12: 8}

TOO_MUCH = "the TIFF has far too much beside its picture"
UNCLEAR = "the TIFF does not say clearly where its picture is"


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
        self.size = file.seek(0, os.SEEK_END)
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
        rows = list(self.entry.iter_unpack(data[:whole]))
        if not self._clear(rows):
            return UNCLEAR
        return next(filter(None, (self._entry(*row) for row in rows)), None)

    def _clear(self, rows):
        """Whether Pillow and the TIFF library find the same entries about the parts of the picture."""
        once = [row[0] for row in rows if row[0] in _ONCE]
        if len(once) > len(set(once)) or _STRIPS & set(once) and _TILES & set(once):
            return False
        total, broken = 0, False
        for tag, kind, count, value in rows:
            size = count * (1 if kind in _PLAIN_BYTES else _NUMBERS.get(kind, 0))
            if size > len(value):
                total += size  # Pillow stops when all lists together are longer than the file
                place, = struct.unpack(self.order + ('Q' if self.big else 'L'), value)
                broken = broken or max(total, place + size) > self.size
            if tag in _ONCE and (broken or not count or kind not in _WHOLE):
                return False
        return True

    def _entry(self, tag, kind, count, value):
        if kind in _PLAIN_BYTES:
            self.bytes += count
        elif kind in _NUMBERS:
            self.numbers += count
        if tag in _PARTS and count > MAX_PARTS:
            return "the TIFF is cut into far too many pieces"
        if self.numbers > MAX_NUMBERS or self.bytes > METADATA_BYTES:
            return TOO_MUCH
        return self._follow(kind, count, value) if tag in _DIRECTORIES else None

    def _follow(self, kind, count, value):
        """Note the directory an entry names; Pillow goes to any whole number, also to 0."""
        if not count or kind not in _WHOLE:
            return None
        form = self.order + _WHOLE[kind]
        if count > 1 or struct.calcsize(form) > len(value):  # the place stands elsewhere in the file
            return TOO_MUCH
        place, = struct.unpack_from(form, value)
        if place >= 0:  # the reader cannot go to another
            self.waiting.append(place)
        return None


def refusal(file):
    """Why Pillow must not open the TIFF ``file``, or ``None``; reads its directories, at most 80 KiB each."""
    if file.seek(0, os.SEEK_END) < 16:
        return None  # not a TIFF; the reader says so
    return _Reader(file).refusal()


def _numbers(image, tags):
    """All values of these entries of the picture's directory."""
    values = [image.tag_v2.get(tag, ()) for tag in tags]
    return [number for value in values for number in (value if isinstance(value, tuple) else (value,))]


def _packed_refusal(image):
    """The TIFF library unpacks each part from its own place in the file."""
    places, lengths = _numbers(image, _PARTS), _numbers(image, _LENGTHS)
    whole = all(isinstance(number, int) and number >= 0 for number in places + lengths)
    if not places or not whole or len(lengths) < len(places) > 1:
        return UNCLEAR
    if sum(lengths) > MAX_COVERS * image.fp.seek(0, os.SEEK_END):
        return "the parts of the TIFF read its file again and again"
    return None


def pixels_refusal(image):
    """Why the pixels of the opened TIFF ``image`` must not be read, or ``None``."""
    compression = str(image.info.get('compression'))
    if 'jpeg' in compression:
        return "the TIFF holds JPEG data"
    if compression != 'raw':
        return _packed_refusal(image)
    covered = sum((right - left) * (bottom - top) for left, top, right, bottom in (part[1] for part in image.tile))
    if covered > MAX_COVERS * len(image.getbands()) * image.size[0] * image.size[1]:
        return "the parts of the TIFF cover its picture again and again"
    return None
