# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How much work an uploaded JPEG may cause: asked after ``Image.open`` and before its pixels are read (#891).

The size of a picture does not say what it costs.  A JPEG is stored in *scans*, and the decoder passes over the
whole picture for each of them, however few bytes it has.  So the scans are counted first:

* **Scans.**  A scan starts with the bytes ``FF DA``, and inside a scan's data that pair cannot stand.  All such
  pairs in the file are counted, wherever they are: the file may lie about its structure, but the decoder never
  meets more scans than that.  The previews that cameras and editors put into a file count too, which the limit
  leaves room for.  Progressive files of the usual programs have 6 (grey), 10 (colour) or 18 (CMYK) scans.
* **Bytes.**  The rest of the work grows with the data.  A colour picture of pure noise at the highest quality
  needs about 4 bytes a pixel.
* **Arithmetic coding** makes much work from few bytes.  No renderer writes it and browsers do not show it.
* **TIFF with JPEG data** has scans in every strip.  Blender does not write it.
"""

import os

MAX_SCANS = 32
MAX_BYTES_PER_PIXEL = 6
# Profiles, embedded previews and the like.
METADATA_BYTES = 16 * 1024 ** 2
# Marker segments before the picture's own header; a file has a few, or some hundred with large metadata.
MAX_SEGMENTS = 2000

_CHUNK = 1024 ** 2
_SCAN = b'\xff\xda'
_ALONE = {0x01, *range(0xD0, 0xD9)}  # markers without a length: TEM, RST0-7, SOI
_FRAMES = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_HUFFMAN_FRAMES = {0xC0, 0xC1, 0xC2}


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


def _next_marker(file):
    """The code of the next marker, found as the decoder does it; ``None`` at the end of the file."""
    byte = file.read(1)
    while byte:
        if byte != b'\xff':
            byte = file.read(1)
            continue
        while byte == b'\xff':
            byte = file.read(1)
        if byte and byte != b'\0':
            return byte[0]
    return None


def _has_usual_coding(file):
    """Whether the picture's own header comes early enough and says Huffman coding."""
    file.seek(0)
    for _segment in range(MAX_SEGMENTS):
        marker = _next_marker(file)
        if marker is None or marker in _FRAMES:
            return marker in _HUFFMAN_FRAMES
        if marker not in _ALONE:
            file.seek(max(0, int.from_bytes(file.read(2), 'big') - 2), os.SEEK_CUR)
    return False


def _jpeg_refusal(file, pixels):
    if file.seek(0, os.SEEK_END) > pixels * MAX_BYTES_PER_PIXEL + METADATA_BYTES:
        return "the JPEG is far larger than a picture of its size needs"
    if not _has_usual_coding(file):
        return "the JPEG is coded in an unusual way"
    if _too_many_scans(file):
        return f"the JPEG has more than {MAX_SCANS} scans"
    return None


def refusal(image):
    """Why the pixels of the just opened ``image`` must not be read, in plain words; ``None`` when they may be.

    Every other format passes.  The place in the file is kept.
    """
    if image.format == 'TIFF':
        return "the TIFF holds JPEG data" if 'jpeg' in str(image.info.get('compression')) else None
    if image.format not in ('JPEG', 'MPO'):  # MPO: a JPEG with more pictures behind the first
        return None
    file = image.fp
    place = file.tell()
    try:
        return _jpeg_refusal(file, image.size[0] * image.size[1])
    finally:
        file.seek(place)
