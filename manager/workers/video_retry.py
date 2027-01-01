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
"""

import time

from django.db import DatabaseError, InterfaceError, close_old_connections, connection

#: What the database raises; a dropped connection may be either.
DATABASE_ERRORS = (DatabaseError, InterfaceError)

#: Seconds before each new try; the last one is also the pause between tries to record the error.
PAUSES = (5, 20, 60)
GAVE_UP = "A database or internal error stopped this build several times; see the manager log, then try again."


def wait(seconds):
    """Pause the calling build thread, then drop a connection the error broke."""
    time.sleep(seconds)
    if not connection.in_atomic_block:
        close_old_connections()
