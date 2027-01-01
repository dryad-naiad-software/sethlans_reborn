# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How a video build goes on after a database error (#899).

A deadlock, a dropped connection or a long SQLite wait must neither lose a
build nor leave it unfinished.  Both kinds of build (``video_assembler``,
``video_queue``) try the whole build again after each pause in
:data:`PAUSES`, and when that does not help, they record :data:`GAVE_UP` as
its error.  That last write is repeated until the database takes it,
since an unfinished build refuses every delete around it.

The manager's start steps that put right what a stopped manager left
unfinished repeat with :func:`repeat_at_start` (#911).
"""

import logging
import time

from django.db import DatabaseError, InterfaceError, ProgrammingError, close_old_connections, connection

logger = logging.getLogger(__name__)

#: What the database raises; a dropped connection may be either.
DATABASE_ERRORS = (DatabaseError, InterfaceError)

#: Seconds before each new try; the last one is also the pause between tries to record the error.
PAUSES = (5, 20, 60)
#: The same for a start step: short, because the web pages answer only after the start steps.
START_PAUSES = (1, 3, 6)
#: No new try of a start step after this many seconds.
START_LIMIT = 20
GAVE_UP = "A database or internal error stopped this build several times; see the manager log, then try again."


def wait(seconds):
    """Pause the calling build thread, then drop a connection the error broke."""
    time.sleep(seconds)
    if not connection.in_atomic_block:
        close_old_connections()


def _not_migrated(exc):
    """A missing table or column: no pause helps (SQLite reports it as an ``OperationalError``)."""
    return isinstance(exc, ProgrammingError) or str(exc).startswith('no such ')


def repeat_at_start(step):
    """Run ``step`` (safe to run twice), again after a database error, four times at most; the last error is raised."""
    began = time.monotonic()
    for pause in START_PAUSES:
        try:
            return step()
        except DATABASE_ERRORS as exc:
            if _not_migrated(exc) or time.monotonic() - began > START_LIMIT:
                raise
            logger.warning("A database error stopped a start step; trying again in %s s: %s", pause, exc)
            wait(pause)
    return step()
