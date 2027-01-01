# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How much work a JPEG may cause (#891): :func:`header_refusal` before it is opened, :func:`refusal` before its pixels
are read.

The size of a picture does not say what it costs.  A JPEG is stored in *scans*, and the decoder passes over the
whole picture for each of them, however few bytes it has.  So the scans are counted first:

* **Scans.**  A scan starts with the bytes ``FF DA``, and inside a scan's data that pair cannot stand.  All such
  pairs in the file are counted, wherever they are: the file may lie about its structure, but the decoder never
  meets more scans than that.  The previews that cameras and editors put into a file count too, which the limit
  leaves room for.  Progressive files of the usual programs have 6 (grey), 10 (colour) or 18 (CMYK) scans.
* **Bytes.**  The rest of the work grows with the data.  A colour picture of pure noise at the highest quality
  needs about 4 bytes a pixel.
* **Arithmetic coding** makes much work from few bytes.  No renderer writes it and browsers do not show it.
* **What stands before the picture** costs time when the file is only opened, so it is limited before that.
"""

import os

from PIL.JpegImagePlugin import MARKER

from .limits import METADATA_BYTES

MAX_SCANS = 32
MAX_BYTES_PER_PIXEL = 6
# Marker segments before the picture; the METADATA_BYTES that may stand there are 512 full ones.
MAX_SEGMENTS = 2000
# Camera data (EXIF) of all its segments: Pillow reads its numbers one by one when it opens the file (#896).  The
# standard allows one segment of 64 KiB.
MAX_EXIF_BYTES = 1024 ** 2

_CHUNK = 1024 ** 2
_SCAN = b'\xff\xda'
_START_OF_SCAN = 0xFFDA
_APP1, _EXIF = 0xFFE1, b'Exif\0\0'
_FRAMES = set(range(0xFFC0, 0xFFD0)) - {0xFFC4, 0xFFC8, 0xFFCC}
_HUFFMAN_FRAMES = {0xFFC0, 0xFFC1, 0xFFC2}


def _too_many_scans(file):
    """Whether ``FF DA`` stands in ``file`` more than :data:`MAX_SCANS` times; reads one chunk at a time."""
    file.seek(0)
    found, last = 0, b''
    while chunk := file.read(_CHUNK):
        found += (last + chunk).count(_SCAN)
        if found > MAX_SCANS:
            return True
        last = chunk[-1:]
    return False


def _skip_segment(file, marker):
    """Go behind the segment; returns how many bytes of camera data it holds."""
    length = max(0, int.from_bytes(file.read(2), 'big') - 2)
    behind = file.tell() + length
    exif = length if marker == _APP1 and file.read(len(_EXIF)) == _EXIF else 0
    file.seek(behind)
    return exif


def _header(file):
    """``(why the header must not be read or None, marker of the picture's own header or None)``.

    Goes through the bytes before the first scan as Pillow's reader does, with its own table of markers, and
    reads nothing of the segments but their kind.  Every segment, and every byte that only fills, is one step.
    """
    file.seek(2)  # behind FF D8
    frame, exif = None, 0
    for _step in range(MAX_SEGMENTS):
        if file.tell() > METADATA_BYTES or exif > MAX_EXIF_BYTES:
            return "the JPEG has far too much in front of its picture", frame
        byte = file.read(1)
        if not byte:
            return None, frame
        if byte != b'\xff':
            continue
        code = file.read(1)
        if code == b'\xff':  # it fills; the next byte is the marker's
            file.seek(-1, os.SEEK_CUR)
            continue
        marker = 0xFF00 | code[0] if code else None
        if marker == _START_OF_SCAN or marker not in MARKER and marker != 0xFF00:
            return None, frame  # the reader stops here too
        if marker != 0xFF00 and MARKER[marker][2] is not None:  # it has a length
            if marker in _FRAMES or marker == 0xFFDE:  # Pillow reads 0xFFDE as one too
                if frame:
                    return "the JPEG has more than one header for its picture", frame
                frame = marker
            exif += _skip_segment(file, marker)
    return "the JPEG has far too much in front of its picture", frame


def header_refusal(file):
    """Why Pillow must not open the JPEG ``file``, or ``None``.

    Pillow reads everything before the picture's first scan, segment by segment, when it opens a JPEG.
    """
    return _header(file)[0]


def refusal(file, pixels):
    """Why the ``pixels`` pixels of the JPEG ``file`` must not be read, or ``None``; reads the whole file."""
    if file.seek(0, os.SEEK_END) > pixels * MAX_BYTES_PER_PIXEL + METADATA_BYTES:
        return "the JPEG is far larger than a picture of its size needs"
    if _header(file)[1] not in _HUFFMAN_FRAMES:
        return "the JPEG is coded in an unusual way"
    if _too_many_scans(file):
        return f"the JPEG has more than {MAX_SCANS} scans"
    return None
