# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Slices of a long id list, for ``pk__in`` writes (issues #413, #252).

SQLite allows 32,766 bound parameters in one statement, so an animation with
more child jobs cannot be written with one ``pk__in=<all ids>``.  A caller
locks the rows once (one ordered ``FOR UPDATE`` query), then writes them in
slices inside the same transaction.
"""

SLICE_SIZE = 1000


def id_slices(ids):
    """Yield ``ids`` (a list, already sorted) in lists of at most ``SLICE_SIZE``."""
    ids = list(ids)
    size = SLICE_SIZE  # read at call time (tests patch it)
    for start in range(0, len(ids), size):
        yield ids[start:start + size]
