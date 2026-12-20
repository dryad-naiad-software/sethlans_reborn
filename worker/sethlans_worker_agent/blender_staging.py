# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Staging and removal folders of the managed Blender folder (#324, #548).

An unpack goes into ``.extract-<version>-<platform>-<id>`` and a removal first renames the version's folder to
``.removing-<version>-<platform>-<id>``; both names are ignored by the version scan, so a quit part-way never
leaves a half-written or half-deleted version that counts as installed. Every folder gets its own unique id, so
a leftover that cannot be deleted never blocks a later install. ``sweep`` clears them at start.

Deleting uses ``fs_safe.remove_tree`` (long paths on Windows, a warning when something stays). The final rename
is retried for up to ``RENAME_WAIT_SECONDS`` while Windows refuses it (a virus scanner holding a file open).
"""
import logging
import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Callable, Optional

from shared.blender_sources import DownloadStoppedError
from sethlans_worker_agent.project_archive import fs_safe, owner_lock

logger = logging.getLogger(__name__)

STAGING_PREFIX = ".extract-"
REMOVING_PREFIX = ".removing-"
RENAME_WAIT_SECONDS = 60.0
RENAME_STEP_SECONDS = 0.5
_IS_WINDOWS = sys.platform == 'win32'  # only Windows refuses a rename while a file is open


def unique_dir(blender_dir: Path, prefix: str, version: str, platform_id: str) -> Path:
    return Path(blender_dir) / f"{prefix}{version}-{platform_id}-{uuid.uuid4().hex[:8]}"


def acquire_folder(blender_dir: Path) -> bool:
    """Take (once per process) the owner lock on the Blender folder; False when another worker process holds it.

    Taken by every install and by the sweep, so a second worker process never deletes what the first is filling.
    """
    return owner_lock.acquire_for_process(blender_dir)


def remove(path, left: str = "it is left for the next start") -> bool:
    """Delete a folder tree (long paths too); a warning and False when something stays."""
    if fs_safe.remove_tree(path):
        return True
    logger.warning("Could not delete %s completely; %s.", path, left)
    return False


def rename_when_free(source, target, stop: Optional[threading.Event] = None,
                     wait: Optional[Callable[[float], bool]] = None,
                     limit: float = RENAME_WAIT_SECONDS) -> None:
    """``os.replace``, retried for up to ``limit`` seconds on ``PermissionError`` (Windows: a file in the
    folder is open; elsewhere a refusal is raised at once).
    ``wait(seconds)`` returns True to end early (default: ``stop.wait``); a stopped wait
    raises ``DownloadStoppedError``. Any other error, or the last refusal, is raised."""
    if wait is None:
        wait = stop.wait if stop is not None else threading.Event().wait
    waited = 0.0
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if not _IS_WINDOWS or waited >= limit:
                raise
        if wait(RENAME_STEP_SECONDS):
            raise DownloadStoppedError("install stopped while waiting to move the version into place")
        waited += RENAME_STEP_SECONDS


def sweep(blender_dir: Path, lock_for: Callable[[str], threading.Lock],
          acquire_owner: Optional[Callable[[Path], bool]] = None) -> None:
    """Remove leftover staging and removal folders. Never raises.

    Only while this process holds the owner lock on the Blender folder (another worker process on the machine
    may be unpacking into it; without the lock nothing is swept), and each folder under its version's install
    lock taken without waiting, so a running install is never swept.
    """
    try:
        if not blender_dir.is_dir():
            return
        if not (acquire_owner or acquire_folder)(blender_dir):  # first: also held when there is nothing to sweep
            logger.info("Leftover Blender folders are not swept: another worker process holds the folder.")
            return
        folders = [f for prefix in (STAGING_PREFIX, REMOVING_PREFIX) for f in blender_dir.glob(f"{prefix}*")]
    except OSError as error:
        logger.warning("Could not look for leftover Blender folders: %s", error)
        return
    for folder in folders:
        lock = lock_for(folder.name[folder.name.index('-') + 1:].split('-')[0])
        if not lock.acquire(blocking=False):
            continue
        try:
            done = remove(folder)
            if done:
                logger.info("Removed the leftover Blender folder %s.", folder.name)
        finally:
            lock.release()
