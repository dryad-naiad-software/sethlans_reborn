# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A larger picture of a finished result, for the large place on the project page (#873).

A JPEG of at most :data:`LONG_SIDE` pixels, never larger than the result, made when it is asked for and
kept in ``large_picture_cache``.  A result Pillow has no reader for (EXR, HDR), one of more than
``sequence_previews.MAX_PIXELS`` (#861) and one more than ``MAX_HEIGHT_PER_WIDTH`` times as tall as wide
(#865) gets none, nor does one that asks for too much work (``picture_work``, #891, #896).  Of a JPEG that may be
found out only when its picture is asked for, because the whole file is read for it; from then on it is not offered
any more.  Colours are those of the small preview; the result's own colour profile is kept, and transparent parts
are grey.

One picture is made at a time in the whole manager: an 8K result takes a few hundred MB of memory for a
moment.  At most :data:`MAX_WAITING` more requests wait for their turn, each at most :data:`WAIT_SECONDS`;
any other gets :class:`Busy` at once, so the threads of the web server stay free.  Who waited for the same
picture finds it made.
"""

import functools
import hashlib
import io
import logging
import os
import threading
from contextlib import contextmanager

from PIL import Image

from .. import picture_work
from ..constants import PILLOW_OPEN_FORMATS
from ..image_utils import MAX_HEIGHT_PER_WIDTH, eight_bit_grey
from . import large_picture_cache as cache
from .sequence_previews import MAX_PIXELS

logger = logging.getLogger(__name__)

LONG_SIDE = 1280
WAIT_SECONDS = 3
MAX_WAITING = 2
_QUALITY = 88
_GREY = 128
_MAX_PROFILE = 1024 ** 2
# Part of the key: count it up when the pictures are made in another way.
_RECIPE = 1

_making = threading.Lock()
_waiting = threading.BoundedSemaphore(MAX_WAITING)


class Busy(Exception):
    """Another picture is being made, or this one just changed: ask again in a moment."""


def key_of(name, status):
    """The key of the result file ``name`` as ``status`` (``os.stat``) shows it: a file written again has another."""
    text = f'{_RECIPE}\n{name}\n{status.st_size}\n{status.st_mtime_ns}'
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


def current_key(file):
    """:func:`key_of` the stored ``file`` (a ``FieldFile``) now; ``None`` when it is not there."""
    try:
        return key_of(file.name, os.stat(file.path))
    except OSError:
        return None


def _usable(image):
    width, height = image.size
    return (0 < width * height <= MAX_PIXELS and height <= MAX_HEIGHT_PER_WIDTH * width
            and image.mode not in ('I', 'F'))  # 32-bit grey: Pillow clips it


@functools.lru_cache(maxsize=4096)
def _refusals(_key):
    """Why the file in this state got no picture when one was asked for: a list that :func:`_make` adds to."""
    return []


@functools.lru_cache(maxsize=4096)
def _header_is_usable(path, _key):
    """Whether the header of the file is one a picture can be made of; asked once for each state of it."""
    try:
        with picture_work.open_picture(path, PILLOW_OPEN_FORMATS) as image:
            return _usable(image)
    except Exception as error:
        if isinstance(error, MemoryError) or getattr(error, 'errno', None) is not None:
            raise  # the disk or the computer, not the picture: not remembered
        return False  # not an image Pillow reads, or a broken one


def can_make(file):
    """Whether there is a large picture of the stored ``file``; reads its header only."""
    key = current_key(file) if file else None
    try:
        return key is not None and not _refusals(key) and _header_is_usable(file.path, key)
    except (OSError, MemoryError):
        return False


@contextmanager
def _my_turn():
    if not _making.acquire(blocking=False):
        if not _waiting.acquire(blocking=False):
            raise Busy
        try:
            if not _making.acquire(timeout=WAIT_SECONDS):
                raise Busy
        finally:
            _waiting.release()
    try:
        yield
    finally:
        _making.release()


def _plain_mode(image):
    """``image`` in a mode that scales well: grey or colour of 8 bits, with transparency when it has some."""
    if image.mode.startswith('I;16'):
        return eight_bit_grey(image)
    if image.mode in ('L', 'LA', 'RGB', 'RGBA') and 'transparency' not in image.info:
        return image
    if image.mode == '1':
        return image.convert('L')
    return image.convert('RGBA' if image.has_transparency_data else 'RGB')


def _profile(image, mode):
    """The colour profile of the result when it describes a picture of ``mode``."""
    profile = image.info.get('icc_profile') or b''
    wanted = b'GRAY' if mode == 'L' else b'RGB '
    return profile if len(profile) <= _MAX_PROFILE and profile[16:20] == wanted else None


def _jpeg(image):
    """The opened ``image`` as the bytes of its large picture."""
    small = _plain_mode(image)
    small.thumbnail((LONG_SIDE, LONG_SIDE), Image.Resampling.LANCZOS)
    if small.mode in ('LA', 'RGBA'):
        flat = Image.new('L' if small.mode == 'LA' else 'RGB', small.size, _GREY if small.mode == 'LA' else (_GREY,) * 3)
        flat.paste(small, mask=small.getchannel('A'))
        small = flat
    buffer = io.BytesIO()
    # Without comment='' Pillow copies the result's own, and fails on a PNG's or a long one.
    small.save(buffer, format='JPEG', quality=_QUALITY, icc_profile=_profile(image, small.mode), comment='')
    return buffer.getvalue()


def _make(file):
    """``(key, data)`` made from the stored ``file``, or ``None`` when that is not possible."""
    try:
        with file.storage.open(file.name, 'rb') as source:
            key = key_of(file.name, os.fstat(source.fileno()))  # of the very file that is read
            with picture_work.open_picture(source, PILLOW_OPEN_FORMATS) as image:
                if not _usable(image):
                    return None
                picture_work.check(image)
                return key, _jpeg(image)
    except FileNotFoundError:
        return None
    except picture_work.Refused as reason:
        logger.warning("No large picture of %s: %s.", file.name, reason)
        _refusals(key).append(reason)
        return None
    except Exception as error:  # Pillow raises many kinds for a broken file
        logger.warning("No large picture of %s: %s", file.name, error.__class__.__name__)
        return None


def picture_of(file):
    """``(key, JPEG bytes)`` of the stored ``file``; ``None`` when there is no large picture of it.

    Raises:
        Busy: it is not made yet and too many others are waiting, or its turn did not come in time.
    """
    key = current_key(file)
    data = cache.get(key) if key else None
    if data is not None:
        return key, data
    if not can_make(file):
        return None
    with _my_turn():
        key = current_key(file)
        data = cache.get(key) if key else None  # made while this request waited
        if data is not None:
            return key, data
        made = _make(file)
        if made is not None:
            cache.put(*made)
        return made
