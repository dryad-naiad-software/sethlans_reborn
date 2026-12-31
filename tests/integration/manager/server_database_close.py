# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Not a test module.  Makes SQLite fail as MySQL, MariaDB and PostgreSQL do when a test closes a file answer."""

import pytest
from django.db.backends.base.base import BaseDatabaseWrapper


@pytest.fixture(autouse=True)
def close_inside_a_transaction_breaks_it(monkeypatch):
    """A server database drops a connection that ``close_old_connections`` finds inside a transaction.

    SQLite's in-memory test database ignores that close, so the test would
    only fail there.  Here the next query raises ``TransactionManagementError``
    on SQLite too.  Close a file answer with
    ``file_answers.close_file_answer``.
    """
    original = BaseDatabaseWrapper.close_if_unusable_or_obsolete

    def close_and_remember(connection):
        original(connection)
        if connection.in_atomic_block and connection.connection is not None \
                and connection.get_autocommit() != connection.settings_dict['AUTOCOMMIT']:
            connection.needs_rollback = True

    monkeypatch.setattr(BaseDatabaseWrapper, 'close_if_unusable_or_obsolete', close_and_remember)
