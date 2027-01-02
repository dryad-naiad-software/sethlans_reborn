# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
New rows whose folder is named after their id never take a folder that is already there (#948).

After an older copy of the database is put back, new rows get ids that were
used before, while the files of the lost rows stay on the disk for 30 days
(:mod:`.media_sweep_age`).  A version or an animation video with such an id
would write over those files, and deleting it would remove them.

The caller reads the names of the folders that are there once
(:func:`names_in`).  :func:`create_with_unused_id` gives an id up when it is
one of them: it deletes the new row and inserts it again.  The database then
counts on, so its counter also moves past the lost ids, and the next row finds
a free one at once.  Inserting with an id of our own choice is no way out: on
PostgreSQL the sequence behind the column does not notice it and gives the
same id again.
"""

import logging
import os

from django.conf import settings

logger = logging.getLogger(__name__)


def names_in(folder):
    """The names in ``folder`` (a storage name below ``MEDIA_ROOT``); none when it is missing or cannot be read.

    A network share may hang: read it before a transaction that holds locks others wait for.
    """
    try:
        return frozenset(os.listdir(os.path.join(settings.MEDIA_ROOT, folder)))
    except OSError:
        return frozenset()


def create_with_unused_id(create, taken):
    """The row ``create()`` inserts, with an id that is not one of the folder names ``taken``.

    Call it in a transaction, so that nobody sees a row that is given up, and
    before anything else is made for the row.  The models it is used for have
    no signal receivers; one that is added would run for those rows too.

    Args:
        create: Inserts one row and returns it; called once for each id.
        taken: What :func:`names_in` gave for the folder that holds the rows' own folders.
    """
    row, given_up = create(), 0
    while str(row.pk) in taken:
        last = row.pk
        type(row).objects.filter(pk=last).delete()
        row, given_up = create(), given_up + 1
        if row.pk <= last:  # never seen: a database that does not count on would keep this going for ever
            logger.warning("%s %s may share the folder of an earlier one.", type(row).__name__, row.pk)
            return row
    if given_up:
        logger.info("%s %s: %s earlier ids were not used, their folders are on the disk already.",
                    type(row).__name__, row.pk, given_up)
    return row
