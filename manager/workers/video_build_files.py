# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Build folders and the move into storage of every video build (video-output
spec VO-ENC-1, VO-ENC-3, VO-ENC-5, VO-ENC-7).

* Each build works in its own folder ``<realpath(MEDIA_ROOT)>/.video-build/
  <uuid4 hex>/``: on the same volume as storage, so frames can be hard-linked
  and the result renamed into place.  ``.video-build`` is created and checked
  first (a real folder, not a link or junction, resolving to itself); only
  then is the build folder made, one level, inside it, so nothing is ever
  created through a linked build root.  :func:`remove_build_folder` removes
  it (``media_remove``: by its unresolved path, a link only as a link).
* :func:`move_into_media` renames a finished file to its storage name with
  ``os.replace`` (the file is never read or copied; an existing file of that
  name is replaced, a link there is replaced, not followed) and returns the
  moved file's ``(st_ino, st_dev)``, so a caller can later remove that file
  only while it is still the one at that name.  The target's folder is
  checked as ``media_remove`` checks a removal, before and after it is
  created.  Any failure is :class:`StoreError`; there is no copy fallback.
* :func:`remove_build_root` removes ``.video-build/`` whole; the serving
  process calls it at start, before the build queue opens.

Remaining race (as in ``media_remove``): the checks and the rename are
separate steps, so a folder on the target's path swapped for a link or
junction between the last check and ``os.replace`` would be followed.  That
needs local write access to ``MEDIA_ROOT``, which only the manager writes.
"""

import logging
import os
import stat
import uuid

from django.conf import settings

from .services import media_remove

logger = logging.getLogger(__name__)

# Module-local, so tests can replace the rename here only.
_replace = os.replace

BUILD_ROOT = '.video-build'
MOVE_FAILED = "The video could not be moved into the media folder."


class StoreError(Exception):
    """The build folder or the move into storage failed; the message is the manager's own."""


def new_build_folder():
    """Create a fresh build folder; returns ``(name, absolute path)``.

    Raises:
        StoreError: the folder does not lie where it was made (a link on the way).
        OSError: it could not be created.
    """
    build_root = os.path.join(os.path.realpath(settings.MEDIA_ROOT), BUILD_ROOT)
    os.makedirs(build_root, exist_ok=True)
    status = os.lstat(build_root)
    if (stat.S_ISLNK(status.st_mode) or os.path.isjunction(build_root) or not stat.S_ISDIR(status.st_mode)
            or os.path.normcase(os.path.realpath(build_root)) != os.path.normcase(build_root)):
        raise StoreError("The video build folder resolves outside the media folder.")
    name = uuid.uuid4().hex
    path = os.path.join(build_root, name)
    os.mkdir(path)
    return name, path


def remove_build_folder(name):
    """Remove the build folder ``name``; a failure is logged, never raised."""
    try:
        media_remove.remove_folder(BUILD_ROOT, name)
    except ValueError as exc:
        logger.warning("Could not remove the video build folder %s: %s", name, exc)


def remove_build_root():
    """VO-ENC-7: remove ``.video-build/`` whole (what stopped builds left); returns whether it is gone."""
    try:
        gone = media_remove.remove_folder(BUILD_ROOT)
    except ValueError as exc:
        logger.warning("Could not remove the video build folder: %s", exc)
        return False
    if gone:
        logger.info("Video build folder %s cleared.", BUILD_ROOT)
    else:
        logger.warning("Video build folder %s not fully cleared (reason logged above); the next start retries.",
                       BUILD_ROOT)
    return gone


def move_into_media(source, name):
    """Rename the file ``source`` to the storage name ``name``; returns its ``(st_ino, st_dev)``.

    Raises:
        StoreError: the target is not a safe path under ``MEDIA_ROOT``, or
            the rename failed (for example another volume).
    """
    try:
        target = media_remove.media_path(name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        media_remove.media_path(name)  # again, now that the folders exist
        _replace(source, target)
        moved = os.stat(target, follow_symlinks=False)
    except (ValueError, OSError) as exc:
        logger.warning("Moving %s into the media folder as %s failed: %s", source, name, exc)
        raise StoreError(MOVE_FAILED) from None
    return moved.st_ino, moved.st_dev


def remove_stored_video(name):
    """Remove the stored video ``name``, then its folder if that is left empty (``media_remove`` rules).

    Used for an animation video's ``.../videos/<video id>/<slug>.<container>``;
    a failure is logged, never raised; what is left is removed by the next
    start sweep (``media_sweep``, VO-DEL-6) once over an hour old.
    """
    try:
        media_remove.remove_file(name)
        media_remove.remove_empty_folder(name.rsplit('/', 1)[0])
    except ValueError as exc:
        logger.warning("Could not remove the video file %s: %s", name, exc)


def is_same_file(name, identity):
    """Whether the stored file ``name`` is still the file of ``identity`` (``(st_ino, st_dev)``)."""
    try:
        status = os.stat(media_remove.media_path(name), follow_symlinks=False)
    except (ValueError, OSError):
        return False
    return (status.st_ino, status.st_dev) == tuple(identity)
