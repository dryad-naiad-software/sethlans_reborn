# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Statements that meet a database error on the default connection (#899).  Not a test module."""

import contextlib
import re

from django.db import OperationalError, connection


@contextlib.contextmanager
def failing_statements(pattern, times):
    """Raise an ``OperationalError`` for the first ``times`` statements matching ``pattern``; yields the matches."""
    wanted, hit = re.compile(pattern), []

    def execute_or_fail(execute, sql, params, many, context):
        if len(hit) < times and wanted.search(sql):
            hit.append(sql)
            raise OperationalError('deadlock detected')
        return execute(sql, params, many, context)

    with connection.execute_wrapper(execute_or_fail):
        yield hit
