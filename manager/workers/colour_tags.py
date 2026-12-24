# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The colour tags the joined picture takes from its first tile (#678).

PNG tiles give their colour chunks as they are; a TIFF or JPEG gives its ICC
profile.  Nothing else of a tile's metadata is carried over.
"""

import struct
import zlib

from .tile_kind import PNG_COLOUR_CHUNKS

PNG_HEADER = 33  # signature and IHDR; the colour chunks go right behind


def png_chunk(name, data):
    """One whole PNG chunk."""
    return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))


def icc_for(kind, grey):
    """The tile's ICC profile when it fits a grey or a colour picture, else None."""
    if not kind.icc or (kind.icc[16:20] == b'GRAY') != grey:
        return None
    return kind.icc


def png_tags(kind, colour_type):
    """The colour chunks for a PNG of ``colour_type``, taken from a tile of ``kind``.

    A profile for the other colour space, and ``sBIT`` of another colour
    type, would not describe the joined picture and are left out.
    """
    grey = colour_type in (0, 4)
    chunks = dict(kind.png_chunks)
    if kind.png_colour_type != colour_type:
        chunks.pop(b'sBIT', None)
    icc = icc_for(kind, grey)
    if icc is None:
        chunks.pop(b'iCCP', None)
    elif kind.png_colour_type is None:  # not from a PNG tile
        chunks[b'iCCP'] = png_chunk(b'iCCP', b'ICC Profile\0\0' + zlib.compress(icc))
    return b''.join(chunks[name] for name in PNG_COLOUR_CHUNKS if name in chunks)


def add_png_tags(data, tags):
    """A PNG file's bytes with ``tags`` inserted before everything after ``IHDR``."""
    return data[:PNG_HEADER] + tags + data[PNG_HEADER:]
