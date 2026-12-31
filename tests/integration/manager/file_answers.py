# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Not a test module.  Closing a file answer (download, preview, anything under /media/) in a test."""

from unittest import mock

from django.db import connections


def close_file_answer(resp):
    """Close a file or streamed response the way the WSGI server does.

    ``close()`` sends ``request_finished``, whose ``close_old_connections``
    closes a connection inside the test's transaction on MySQL, MariaDB and
    PostgreSQL (SQLite's in-memory test database ignores it), which breaks
    every later query of the test. Taking that receiver off is not enough:
    for a stream read part-way, the test client's close wrapper runs inside
    this close and connects it again before the signal goes out. So the
    connection's close check does nothing here.
    """
    with mock.patch.object(connections['default'], 'close_if_unusable_or_obsolete'):
        resp.close()
