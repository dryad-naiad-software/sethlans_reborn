# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How much work an uploaded JPEG may cause (#891): :func:`open_picture` instead of ``Image.open``, and :func:`check`
before the pixels are read.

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
* **TIFF with JPEG data** has scans in every strip.  Blender does not write it.
"""

import os

from PIL import Image
from PIL.JpegImagePlugin import MARKER

MAX_SCANS = 32
MAX_BYTES_PER_PIXEL = 6
# What may stand before the picture: profiles, embedded previews and the like.  The largest colour profile a JPEG
# can hold is just under 16 MiB (255 segments of 64 KiB); this leaves as much again for the rest.
METADATA_BYTES = 32 * 1024 ** 2
# Marker segments before the picture; 32 MiB of full ones are 512.
MAX_SEGMENTS = 2000

_CHUNK = 1024 ** 2
_SCAN = b'\xff\xda'
_START_OF_SCAN = 0xFFDA
_FRAMES = set(range(0xFFC0, 0xFFD0)) - {0xFFC4, 0xFFC8, 0xFFCC}
_HUFFMAN_FRAMES = {0xFFC0, 0xFFC1, 0xFFC2}


class Refused(ValueError):
    """The picture asks for too much work; the text says why, in plain words."""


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


def _header(file):
    """``(why the header must not be read or None, marker of the picture's own header or None)``.

    Goes through the bytes before the first scan as Pillow's reader does, with its own table of markers, and
    reads none of the segments.  Every segment, and every byte that only fills, is one step.
    """
    file.seek(2)  # behind FF D8
    frame = None
    for _step in range(MAX_SEGMENTS):
        if file.tell() > METADATA_BYTES:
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
            file.seek(max(0, int.from_bytes(file.read(2), 'big') - 2), os.SEEK_CUR)
    return "the JPEG has far too much in front of its picture", frame


def _jpeg_refusal(file, pixels):
    if file.seek(0, os.SEEK_END) > pixels * MAX_BYTES_PER_PIXEL + METADATA_BYTES:
        return "the JPEG is far larger than a picture of its size needs"
    if _header(file)[1] not in _HUFFMAN_FRAMES:
        return "the JPEG is coded in an unusual way"
    if _too_many_scans(file):
        return f"the JPEG has more than {MAX_SCANS} scans"
    return None


def open_picture(source, formats):
    """``Image.open`` of the path or file ``source``; a JPEG whose header alone would keep the reader busy is refused.

    Pillow reads everything before the picture's first scan, segment by segment, when it opens a JPEG.

    Raises:
        Refused: more than :data:`MAX_SEGMENTS` segments, or more than :data:`METADATA_BYTES`, before the picture.
    """
    if not hasattr(source, 'read'):
        with open(source, 'rb') as file:
            _check_header(file)
    else:
        _check_header(source)
    return Image.open(source, formats=formats)


def _check_header(file):
    file.seek(0)
    if file.read(3) == b'\xff\xd8\xff':  # what Pillow takes for a JPEG
        reason, _frame = _header(file)
        if reason:
            raise Refused(reason)
    file.seek(0)


def check(image):
    """Raise :class:`Refused` when the pixels of the just opened ``image`` must not be read.

    Every format but JPEG, and TIFF with JPEG data, passes.  The place in the file is kept.
    """
    if image.format == 'TIFF' and 'jpeg' in str(image.info.get('compression')):
        raise Refused("the TIFF holds JPEG data")
    if image.format not in ('JPEG', 'MPO'):  # MPO: a JPEG with more pictures behind the first
        return
    file = image.fp
    place = file.tell()
    try:
        reason = _jpeg_refusal(file, image.size[0] * image.size[1])
    finally:
        file.seek(place)
    if reason:
        raise Refused(reason)
