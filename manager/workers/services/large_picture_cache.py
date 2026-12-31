# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The folder of the large pictures that were made (#873): ``settings.LARGE_PICTURE_ROOT``.

One ``<key>.jpg`` for each picture; the key (64 hex digits) names one state of one result file
(``large_pictures.key_of``), so a file is never changed, only added and removed.  Reading one marks it as
used (its modification time); when the folder holds more than :data:`LIMIT_BYTES` the ones not used for
longest go.  Files with other names are left alone, apart from old ``.part`` leftovers.  Everything here can be
made again: the folder may be deleted at any time, and a file that cannot be written or removed is only a
line in the log.

:func:`put` runs for one picture at a time (``large_pictures``); :func:`get` at any time.
"""

import logging
import os
import re
import tempfile
import time
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

LIMIT_BYTES = 1024 ** 3
# After a clean-up, so that not every new picture needs one.
KEPT_BYTES = LIMIT_BYTES * 9 // 10
_PICTURE_NAME = re.compile(r'[0-9a-f]{64}\.jpg')
_PART = '.part'
_PART_SECONDS = 3600  # a leftover of a manager that was stopped while writing


def _path(key):
    return Path(settings.LARGE_PICTURE_ROOT) / f'{key}.jpg'


def get(key):
    """The bytes of the picture ``key``, now the one used last; ``None`` when it is not there."""
    path = _path(key)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        logger.warning("Could not read a large picture: %s", error.__class__.__name__)
        return None
    try:
        os.utime(path)
    except OSError:  # not marked as used; what was read is good
        pass
    return data


def put(key, data):
    """Store the picture whole or not at all, then make room."""
    path, part = _path(key), None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=_PART, delete=False) as file:
            part = file.name
            file.write(data)
        os.replace(part, path)
    except OSError as error:
        logger.warning("Could not store a large picture: %s", error.__class__.__name__)
        if part is not None:
            _remove(part)
        return
    _make_room(path.parent, path.name)


def _remove(path):
    try:
        os.unlink(path)
    except OSError:  # gone already, or open on Windows: the next clean-up takes it
        return False
    return True


def _files(folder):
    """``[(used at, size, name)]`` of the pictures, the one used last first; removes old leftovers."""
    found, old = [], time.time() - _PART_SECONDS
    with os.scandir(folder) as entries:
        for entry in entries:
            status = entry.stat(follow_symlinks=False)
            if _PICTURE_NAME.fullmatch(entry.name):
                found.append((status.st_mtime, status.st_size, entry.name))
            elif entry.name.endswith(_PART) and status.st_mtime < old:
                _remove(entry.path)
    return sorted(found, reverse=True)


def _make_room(folder, newest):
    """Remove the pictures not used for longest once the folder is over its limit; ``newest`` stays."""
    try:
        files = _files(folder)
    except OSError as error:
        logger.warning("Could not look through the large pictures: %s", error.__class__.__name__)
        return
    total = sum(size for _used, size, _name in files)
    if total <= LIMIT_BYTES:
        return
    while files and total > KEPT_BYTES:
        _used, size, name = files.pop()
        if name != newest and _remove(folder / name):
            total -= size
