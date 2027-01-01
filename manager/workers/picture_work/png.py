# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How much work a PNG may cause (#896).

A PNG is a row of *chunks*, each with 12 bytes around its data.  Pillow goes through all of them in Python, however
little is in them, so they are counted here, by their lengths alone:

* **Chunks of picture data.**  Most programs write 8 KiB or more in each, some one for every row of the picture.
  :data:`MAX_DATA_CHUNKS` may be of any size; beyond that each needs 4 KiB of file behind it.
* **All other chunks** together: their number and their bytes.  Blender writes about 20 when it notes the scene, the
  time, the camera and so on in the file.
* **Packed ones** among them (colour profile, packed text): each may unpack to 1 MiB.
"""

import os
import re

from .limits import METADATA_BYTES

MAX_DATA_CHUNKS = 50_000
MAX_OTHER_CHUNKS = 2000
MAX_PACKED_CHUNKS = 200
# The largest picture Pillow opens (179 million pixels, 16 bits, with transparency) in chunks of 4 KiB is 350,000.
MOST_DATA_CHUNKS = 500_000

_FIRST_CHUNK = 8
_BYTES_PER_DATA_CHUNK = 4096
_DATA = {b'IDAT', b'fdAT', b'fcTL'}  # the last two: of an animation
_PACKED = {b'iCCP', b'zTXt', b'iTXt'}
_is_name = re.compile(rb'\w{4}').fullmatch


def _chunks(file):
    """``(name, length)`` of each chunk up to the end of the picture, or to where the reader gives up."""
    file.seek(_FIRST_CHUNK)
    while True:
        head = file.read(8)
        name = head[4:]
        if name == b'IEND' or not _is_name(name):
            return
        length = int.from_bytes(head[:4], 'big')
        yield name, length
        file.seek(length + 4, os.SEEK_CUR)


def refusal(file):
    """Why Pillow must not open the PNG ``file``, or ``None``; reads 8 bytes of each chunk."""
    data_left = min(MAX_DATA_CHUNKS + file.seek(0, os.SEEK_END) // _BYTES_PER_DATA_CHUNK, MOST_DATA_CHUNKS)
    others_left, packed_left, bytes_left = MAX_OTHER_CHUNKS, MAX_PACKED_CHUNKS, METADATA_BYTES
    for name, length in _chunks(file):
        if name in _DATA:
            data_left -= 1
            if data_left < 0:
                return "the PNG is cut into far too many pieces"
            continue
        others_left -= 1
        packed_left -= name in _PACKED
        bytes_left -= length
        if min(others_left, packed_left, bytes_left) < 0:
            return "the PNG has far too much beside its picture"
    return None
