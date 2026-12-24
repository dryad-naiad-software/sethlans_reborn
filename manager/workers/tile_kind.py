# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a tile file holds: its bit depth, channels and colour tags (#663, #678).

Read from the file itself, never from the render settings: the scene may
decide the depth.  :func:`tile_kind` takes an opened, not yet loaded image.
"""

from dataclasses import dataclass, field

# Colour tags of a PNG, in the order they are written (#678): cICP and iCCP
# before sRGB.  Nothing else is copied: text chunks and EXIF can name files
# and machines.  Each with its longest length: a longer one is no colour tag.
MAX_PROFILE = 4 * 1024 * 1024
PNG_COLOUR_CHUNKS = {b'cICP': 4, b'iCCP': MAX_PROFILE, b'sRGB': 1, b'gAMA': 4, b'cHRM': 32, b'sBIT': 4}

PNG_CHANNELS = {0: 1, 2: 3, 6: 4}  # PNG colour type -> channels the join can write
ASSOCIATED, UNASSOCIATED = 1, 2  # TIFF ExtraSamples


@dataclass(frozen=True)
class TileKind:
    """``channels`` 0 means a kind of 16-bit file the join cannot write; unused for 8-bit tiles."""

    deep: bool = False
    channels: int = 0
    alpha: int = 0  # ASSOCIATED, UNASSOCIATED or 0 for no alpha
    compressed: bool = True  # TIFF only: whether the file is compressed
    png_colour_type: int = None
    png_chunks: dict = field(default_factory=dict)  # chunk type -> the whole chunk
    icc: bytes = None

    @property
    def layout(self):
        return self.deep, self.channels, self.alpha


def tile_kind(image):
    """The :class:`TileKind` of an opened image (before ``load``)."""
    icc = image.info.get('icc_profile')
    if not isinstance(icc, bytes) or len(icc) > MAX_PROFILE:  # a TIFF tag can hold any type
        icc = None
    if image.format == 'PNG':
        return _png_kind(image, icc)
    if image.format == 'TIFF':
        return _tiff_kind(image.tag_v2, icc)
    return TileKind(icc=icc)


def _png_kind(image, icc):
    image.fp.seek(0)
    header = image.fp.read(26)  # signature, IHDR: width, height, depth, colour type
    depth, colour_type = header[24], header[25]
    deep = depth == 16
    channels = 0 if 'transparency' in image.info else PNG_CHANNELS.get(colour_type, 0)
    return TileKind(
        deep=deep, channels=channels, alpha=UNASSOCIATED if channels == 4 else 0,
        png_colour_type=colour_type, png_chunks=_colour_chunks(image.fp), icc=icc,
    )


def _colour_chunks(stream):
    """The first chunk of each colour type before the first ``IDAT``, byte for byte."""
    found = {}
    stream.seek(8)
    while True:
        head = stream.read(8)
        if len(head) < 8 or head[4:] in (b'IDAT', b'IEND'):
            return found
        length, name = int.from_bytes(head[:4], 'big'), head[4:]
        if name not in found and length <= PNG_COLOUR_CHUNKS.get(name, -1):
            found[name] = head + stream.read(length + 4)
        else:
            stream.seek(length + 4, 1)


def _tiff_kind(tags, icc):
    bits = tags.get(258, (1,))
    if 16 not in bits:
        return TileKind(icc=icc)
    photometric, samples, extra = tags.get(262), tags.get(277, 1), tuple(tags.get(338, ()))
    plain = (
        set(bits) == {16} and set(tags.get(339, (1,))) == {1}  # unsigned integers
        and tags.get(284, 1) == 1 and tags.get(274, 1) == 1  # not planar, not rotated
    )
    layouts = {(1, 1, ()): (1, 0), (2, 3, ()): (3, 0), (2, 4, (1,)): (4, ASSOCIATED), (2, 4, (2,)): (4, UNASSOCIATED)}
    channels, alpha = layouts.get((photometric, samples, extra), (0, 0)) if plain else (0, 0)
    compressed = tags.get(259, 1) != 1
    if not compressed and tags.get(317, 1) != 1:
        channels = 0  # a predictor without compression is not applied by the reader
    return TileKind(deep=True, channels=channels, alpha=alpha, compressed=compressed, icc=icc)
