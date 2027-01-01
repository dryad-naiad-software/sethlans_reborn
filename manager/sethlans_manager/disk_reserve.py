# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The free space that uploads leave on the manager's disk.

The data disk also holds the database, the joined pictures and the videos,
so an upload is refused while there is still room for them:

* ``RESERVE_FOR_UPLOADS``, 5 GiB, for what people send (scenes). The setup
  page warns below 20 GB, so a healthy disk is far from it.
* ``RESERVE_FOR_RESULTS``, 1 GiB, for what workers send (pictures, frames,
  sound): a render that is finished is worth more than a new scene, so
  the results still fit when scenes no longer do.

Each is checked with the size the sender names, then every ``CHECK_STEP``
bytes while the body is stored, without the size: uploads that run
together, or a body of unknown size, stop at the reserve itself.

A body is stored twice: Waitress writes it to the system's temporary
folder (:func:`body_refusal`, called by ``upload_channel``), then Django
writes the files in it to ``FILE_UPLOAD_TEMP_DIR`` (``workers.upload_room``).
On one disk both copies exist for a moment. A temporary folder on a disk of
its own (it can be a small one in memory) keeps the smaller of
``TEMP_RESERVE`` and ``TEMP_RESERVE_SHARE`` of that disk's size.

A disk whose free space cannot be read refuses nothing.

Admins are told before that: an alert below ``ALERT_BELOW``, cleared above
``ALERT_CLEARED_ABOVE`` (``workers.services.disk_alert``, #932).
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile

from sethlans_manager.body_limits import GIB, MIB, RESULT_CLASS
from sethlans_manager.upload_refusals import InsufficientStorage
from shared.data_folder import free_bytes

logger = logging.getLogger(__name__)

RESERVE_FOR_UPLOADS = 5 * GIB
RESERVE_FOR_RESULTS = 1 * GIB
ALERT_BELOW = 2 * RESERVE_FOR_UPLOADS
ALERT_CLEARED_ABOVE = 3 * RESERVE_FOR_UPLOADS
TEMP_RESERVE = 1 * GIB
TEMP_RESERVE_SHARE = 0.05
CHECK_STEP = 16 * MIB

DISK_FULL_CODE = 'disk_full'
DISK_FULL_TEXT = ("The manager's disk does not have enough free space for this upload. "
                  "Ask an administrator to free some space, then try again.")
# A full disk does not empty itself: the longest pause a worker takes.
RETRY_AFTER_SECONDS = 60

_RESULT_PREFIX = '/api/jobs/'  # only workers upload below it


def has_room(folder, size: int, reserve: int, level: int = logging.WARNING) -> bool:
    """Whether ``size`` more bytes on the disk of ``folder`` leave ``reserve`` free; True when that cannot be read.

    A "no" goes to the log at ``level``.
    """
    free = free_bytes(folder)
    if free is None or free - size >= reserve:
        return True
    logger.log(level, "Refusing an upload: %.1f GiB free on the disk of %s, %.1f GiB to store, %.1f GiB kept free.",
               free / GIB, folder, size / GIB, reserve / GIB)
    return False


def _same_disk(first, second) -> bool:
    try:
        return os.stat(first).st_dev == os.stat(second).st_dev
    except OSError:
        return False


def _temp_reserve(folder) -> int:
    """What a temporary folder on a disk of its own keeps free; ``OSError`` when its size cannot be read."""
    return min(TEMP_RESERVE, int(shutil.disk_usage(folder).total * TEMP_RESERVE_SHARE))


def _temp_fits(folder, size: int, level: int) -> bool:
    try:
        reserve = _temp_reserve(folder)
    except OSError:
        return True
    return has_room(folder, size, reserve, level)


def _body_fits(path: str, size: int, level: int) -> bool:
    from django.conf import settings

    reserve = RESERVE_FOR_RESULTS if path.startswith(_RESULT_PREFIX) else RESERVE_FOR_UPLOADS
    temp, store = tempfile.gettempdir(), settings.FILE_UPLOAD_TEMP_DIR
    if _same_disk(temp, store):
        return has_room(store, 2 * size, reserve, level)
    return _temp_fits(temp, size, level) and has_room(store, size, reserve, level)


def body_refusal(path: str, size: int, level: int = logging.WARNING):
    """``None``, or the Waitress error for ``size`` more bytes of a large body to ``path``.

    Runs on the network thread: it looks only at the temporary and the data
    folder, never at a media folder that may be on another computer. Never raises.
    Asking for the free space of the data folder there is fine for a local folder: it answers at once.
    JSON results (at most 1 MiB) hold no file and always pass.
    ``level`` is the log level of a refusal: a question asked before anything is sent passes ``DEBUG``.
    """
    try:
        if RESULT_CLASS.matches(path) or _body_fits(path, size, level):
            return None
    except Exception:  # noqa: BLE001 - not known is not full
        logger.exception("The free space for an upload could not be checked")
        return None
    return InsufficientStorage(DISK_FULL_TEXT, [('Retry-After', str(RETRY_AFTER_SECONDS))])
