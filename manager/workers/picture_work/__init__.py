# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How much work a picture made elsewhere may cause (#891, #896): the one way the manager opens one.

:func:`open_picture` stands for ``Image.open``, and :func:`check` comes before the pixels are read.  Both read
from the structure of the file what it will ask of the reader, without decoding anything, and raise
:class:`Refused` beyond limits that are far above what programs write.  The limits of each kind of file are in
``jpeg``, ``png`` and ``tiff``.  A TGA needs none: its header has a fixed size, and its pixels cost what their
number says.

What makes a file slow to *open* is refused by :func:`open_picture`, so also at an upload.  What only makes its
pixels slow to read is refused by :func:`check`: such a result is kept, and has no preview.
"""

from PIL import Image

from . import jpeg, png, tiff
from .limits import Refused

__all__ = ['Refused', 'check', 'open_picture']

_BMP_HEADER = 124  # the longest there is


def _bmp_refusal(file):
    file.seek(14)
    if int.from_bytes(file.read(4), 'little') > _BMP_HEADER:
        return "the BMP has far too long a header"
    return None


# The first bytes by which Pillow knows each kind.
_HEADER_CHECKS = {
    b'\xff\xd8\xff': jpeg.header_refusal,
    b'\x89PNG\r\n\x1a\n': png.refusal,
    b'BM': _bmp_refusal,
    **dict.fromkeys(tiff.MAGIC, tiff.refusal),
}


def _check_header(file):
    file.seek(0)
    start = file.read(8)
    reason = next((refusal(file) for magic, refusal in _HEADER_CHECKS.items() if start.startswith(magic)), None)
    file.seek(0)
    if reason:
        raise Refused(reason)


def open_picture(source, formats):
    """``Image.open`` of the path or file ``source``, unless opening it alone would keep the reader busy.

    Raises:
        Refused: before Pillow sees the file.
    """
    if not hasattr(source, 'read'):
        with open(source, 'rb') as file:
            _check_header(file)
    else:
        _check_header(source)
    return Image.open(source, formats=formats)


def _pixels_refusal(image):
    if image.format in ('JPEG', 'MPO'):  # MPO: a JPEG with more pictures behind the first
        return jpeg.refusal(image.fp, image.size[0] * image.size[1])
    if image.format == 'TIFF':
        return tiff.pixels_refusal(image)
    if image.format == 'BMP' and image.info.get('compression') in (image.RLE8, image.RLE4):
        return "the BMP is packed"  # Pillow unpacks it byte by byte in Python; no renderer writes it
    return None


def check(image):
    """Raise :class:`Refused` when the pixels of the just opened ``image`` must not be read.

    The place in the file is kept.
    """
    place = image.fp.tell()
    try:
        reason = _pixels_refusal(image)
    finally:
        image.fp.seek(place)
    if reason:
        raise Refused(reason)
