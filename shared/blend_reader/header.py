# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``.blend`` file header and the block-header layout it selects
(Blender scenes SC-RD-4).

Two headers are read, little-endian only:

* the 12-byte legacy header ``BLENDER`` + ``_`` (4-byte pointers) or ``-``
  (8-byte pointers) + ``v`` + three version digits;
* the 17-byte header ``BLENDER17-01v`` + four version digits (Blender 5.x),
  whose blocks use ``LargeBHead8``.

A ``V`` (big-endian) file is "unsupported .blend (big-endian)"; anything
else is "unsupported .blend header". The block-header layouts (``BHead4``,
``SmallBHead8``, ``LargeBHead8``) are those of Blender's
``BLO_core_bhead.hh``, as BAT 1.23's ``blendfile/header.py``
(GPL-2.0-or-later, Blender Foundation) reads them; this module is adapted
from it.
"""
import re
import struct
from dataclasses import dataclass

from shared.blend_reader.errors import BlendReadError

LEGACY_SIZE = 12
LARGE_SIZE = 17
LARGE_PREFIX = b'BLENDER17'
UNSUPPORTED = "unsupported .blend header"
TRUNCATED = "unreadable .blend: truncated header"
BIG_ENDIAN = "unsupported .blend (big-endian)"

_LEGACY = re.compile(rb'BLENDER([_-])([vV])(\d{3})\Z')
_LARGE = re.compile(rb'BLENDER17-01([vV])(\d{4})\Z')

# (code, len, old, SDNAnr, nr) in file order, by layout name.
BHEAD4 = struct.Struct('<4siIii')
SMALL_BHEAD8 = struct.Struct('<4siQii')
LARGE_BHEAD8 = struct.Struct('<4siQqq')  # code, SDNAnr, old, len, nr


@dataclass(frozen=True)
class FileHeader:
    size: int           # bytes taken by the header (12 or 17)
    pointer_size: int   # 4 or 8
    version: int        # e.g. 277, 405, 500
    large_bhead: bool   # LargeBHead8 (17-byte header)

    @property
    def bhead(self) -> struct.Struct:
        if self.large_bhead:
            return LARGE_BHEAD8
        return BHEAD4 if self.pointer_size == 4 else SMALL_BHEAD8

    def unpack_bhead(self, raw: bytes):
        """``(code, sdna, old, length, count)`` of one block header."""
        if self.large_bhead:
            code, sdna, old, length, count = LARGE_BHEAD8.unpack(raw)
        else:
            code, length, old, sdna, count = self.bhead.unpack(raw)
        return code, sdna, old, length, count


def parse_header(raw: bytes) -> FileHeader:
    """The header that ``raw`` holds exactly (12 bytes, or 17 for ``BLENDER17``)."""
    if raw.startswith(LARGE_PREFIX):
        if len(raw) < LARGE_SIZE:
            raise BlendReadError(TRUNCATED)
        match = _LARGE.match(raw[:LARGE_SIZE])
        if match is None:
            raise BlendReadError(UNSUPPORTED)
        if match.group(1) == b'V':
            raise BlendReadError(BIG_ENDIAN)
        return FileHeader(size=LARGE_SIZE, pointer_size=8, version=int(match.group(2)), large_bhead=True)
    if len(raw) < LEGACY_SIZE:
        raise BlendReadError(TRUNCATED)
    match = _LEGACY.match(raw[:LEGACY_SIZE])
    if match is None:
        raise BlendReadError(UNSUPPORTED)
    if match.group(2) == b'V':
        raise BlendReadError(BIG_ENDIAN)
    pointer_size = 4 if match.group(1) == b'_' else 8
    return FileHeader(size=LEGACY_SIZE, pointer_size=pointer_size, version=int(match.group(3)), large_bhead=False)
