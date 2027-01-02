# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
New rows whose folder is named after their id never take a folder that is already there (#948).

After an older copy of the database is put back, new rows get ids that were
used before, while the files of the lost rows stay on the disk for 30 days
(:mod:`.media_sweep_age`).  A version or an animation video with such an id
would write over those files, and deleting it would remove them.

:func:`create_with_unused_folder` gives an id up when its folder exists: it
deletes the new row and inserts it again.  The database then counts on, so
its counter also moves past the lost ids, and the next row finds a free one
at once.  Inserting with an id of our own choice is no way out: on PostgreSQL
the sequence behind the column does not notice it and gives the same id again.
"""

import logging
import os

from django.conf import settings

logger = logging.getLogger(__name__)


def create_with_unused_folder(create, folder_of):
    """The row ``create()`` inserts, with an id whose folder is not on the disk yet.

    Call it in a transaction, so that nobody sees a row that is given up, and
    before anything else is made for the row.  The models it is used for have
    no signal receivers; one that is added would run for those rows too.

    A media folder that cannot be reached counts as having no such folder
    (``lexists`` is then False): the first row is taken.

    Args:
        create: Inserts one row and returns it; called once for each id.
        folder_of: The storage name of the folder of a row, below ``MEDIA_ROOT``.
    """
    row, given_up = create(), 0
    while os.path.lexists(os.path.join(settings.MEDIA_ROOT, folder_of(row))):
        taken = row.pk
        type(row).objects.filter(pk=taken).delete()
        row, given_up = create(), given_up + 1
        if row.pk <= taken:  # never seen: a database that does not count on would keep this going for ever
            logger.warning("%s %s may share the folder of an earlier one.", type(row).__name__, row.pk)
            return row
    if given_up:
        logger.info("%s %s: %s earlier ids were not used, their folders are on the disk already.",
                    type(row).__name__, row.pk, given_up)
    return row
