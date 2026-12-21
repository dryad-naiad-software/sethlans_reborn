# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Start-up sweep of the worker's output folder (#552).

Each Blender job renders into ``<worker output folder>/<job id>/`` (#248) and
removes that folder after the upload or a stop. A worker that was killed, a
locked file, or a failed upload leaves the folder behind. A file kept after a
failed upload is for a person to fetch (the job's error text says so), and
nothing retries it, so it stays ``job_output.KEEP_DAYS`` days (by the newest
modification time of anything inside) and then goes.

The sweep runs first thing at worker start, so no job of this process is
running. It takes the owner lock on the output folder, so a second worker
process on the same data folder never deletes the first one's running job.

Only an entry named like the folders the worker makes (the numeric job id) is
touched. A link with such a name is removed itself, never followed. A delete
that fails is logged and skipped; the sweep never raises.
"""
import logging
import os
import re
import stat
import time

from sethlans_worker_agent import config
from sethlans_worker_agent.job_output import KEEP_DAYS
from sethlans_worker_agent.project_archive import fs_safe, owner_lock

logger = logging.getLogger(__name__)

_JOB_FOLDER = re.compile(r'[0-9]+')


def newest_mtime(path) -> float:
    """The newest modification time of ``path`` and of everything inside it; links are not followed."""
    newest = fs_safe.lstat(path).st_mtime
    pending = [os.fspath(path)]
    while pending:
        with os.scandir(fs_safe.long_path(pending.pop())) as entries:
            for entry in entries:
                st = entry.stat(follow_symlinks=False)
                newest = max(newest, st.st_mtime)
                if stat.S_ISDIR(st.st_mode) and not fs_safe.is_reparse(st):
                    pending.append(entry.path)
    return newest


def _is_due(entry, limit: float) -> bool:
    """True when the entry is a link, or a folder whose newest content is older than ``limit``."""
    st = entry.stat(follow_symlinks=False)
    if fs_safe.is_reparse(st):
        return True
    return stat.S_ISDIR(st.st_mode) and newest_mtime(entry.path) < limit


def sweep_output_dir(now=time.time) -> int:
    """Remove job folders older than ``KEEP_DAYS`` days from the output folder; the number removed.

    ``now``: the clock (seconds since the epoch), injected by tests. Never raises.
    """
    root = config.WORKER_OUTPUT_DIR
    limit = now() - KEEP_DAYS * 86400
    try:
        if not os.path.isdir(root):
            return 0
        if not owner_lock.acquire_for_process(root):
            logger.info("Leftover job folders are not swept: another worker process holds the output folder.")
            return 0
        with os.scandir(root) as entries:
            candidates = [e for e in entries if _JOB_FOLDER.fullmatch(e.name)]
    except OSError as exc:
        logger.warning("Could not read the output folder %s: %s", root, exc)
        return 0
    removed = 0
    for entry in candidates:
        try:
            if _is_due(entry, limit) and fs_safe.remove_tree(entry.path):
                removed += 1
        except OSError as exc:
            logger.warning("Could not remove the leftover job folder %s: %s", entry.path, exc)
    if removed:
        logger.info("Removed %d leftover job folder(s) from %s", removed, root)
    return removed
