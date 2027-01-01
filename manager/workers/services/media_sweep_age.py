# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How long the start sweep keeps what the database does not know (#927).

An older copy of the database put back does not know the newer pictures,
scenes and versions on the disk.  So every step of the sweep (project,
scene and version folders, orphan files) removes an unknown entry only
when it is more than :data:`KEEP_UNKNOWN_DAYS` old, by its own ``lstat``
mtime; an entry that is kept is counted in the :class:`SweepBudget`.

A folder is as old as the newest entry in it (:func:`may_remove_folder`):
its own time does not change when a file further down is written.
"""

import logging
import os
import stat
import time

logger = logging.getLogger(__name__)

KEEP_UNKNOWN_DAYS = 30
KEEP_UNKNOWN_SECONDS = KEEP_UNKNOWN_DAYS * 24 * 3600


class SweepBudget:
    """The time limit of steps 3-5 and what they did not remove.

    ``left`` counts the entries skipped once the time is spent;
    ``kept_folders`` (names such as ``assets/<uuid>``) and ``kept_files``
    (a count) are the unknown entries that are too young to go.
    """

    def __init__(self, seconds, clock=time.monotonic):
        self._clock = clock
        self._end = clock() + seconds
        self.left = 0
        self.kept_folders = set()
        self.kept_files = 0

    def spent(self):
        return self._clock() >= self._end

    def skip(self, count=1):
        self.left += count


def is_old(status, now):
    return now - status.st_mtime > KEEP_UNKNOWN_SECONDS


def _all_old(folder, now, budget):
    """Whether everything below ``folder`` is old (links never entered); ``None`` when the time ran out first.

    Ends at the first entry that is young.
    """
    pending = [folder]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if budget.spent():
                    return None
                if not is_old(entry.stat(follow_symlinks=False), now):
                    return False
                if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                    pending.append(entry.path)
    return True


def may_remove_folder(path, name, status, now, budget):
    """Whether the unknown folder ``path`` (``name`` in the log, ``status`` its ``lstat``) is old enough to go.

    A link or junction is judged by its own time only.  A folder that stays
    is counted in ``budget``: as kept when it is young, as left when the
    time ran out.  One that cannot be read through stays too, and is logged.
    """
    old = is_old(status, now)
    if old and budget.spent():
        old = None
    elif old and stat.S_ISDIR(status.st_mode) and not os.path.isjunction(path):
        try:
            old = _all_old(path, now, budget)
        except OSError as exc:
            logger.warning("Not removing %s: could not check how old its files are (%s).", name, exc.__class__.__name__)
            return False
    if old is None:
        budget.skip()
    elif not old:
        budget.kept_folders.add(name)
    return bool(old)
