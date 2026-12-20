# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for ``sethlans_manager.error_text.short_error``: the one-line
exit-11 reason of a failed migrate, collectstatic or first start
(FR-FS-0), which never carries a database's ``DETAIL:`` text.
"""
import pytest
from django.db import IntegrityError, OperationalError

from sethlans_manager.error_text import short_error, short_stderr


@pytest.mark.parametrize("error, text", [
    pytest.param(IntegrityError('duplicate key value violates unique constraint "auth_user_username_key"\n'
                                "DETAIL:  Key (username)=(farmadmin) already exists."),
                 'IntegrityError: duplicate key value violates unique constraint "auth_user_username_key"',
                 id="postgres-detail-line"),
    pytest.param(OperationalError("could not connect DETAIL: host=db user=farmadmin"),
                 "OperationalError: could not connect", id="detail-on-the-first-line"),
    pytest.param(OperationalError("first line\nsecond line"), "OperationalError: first line", id="first-line-only"),
    pytest.param(OperationalError("DETAIL: Key (username)=(farmadmin)"), "OperationalError", id="only-detail"),
    pytest.param(OperationalError(), "OperationalError", id="no-message"),
    pytest.param(IntegrityError("(1062, \"Duplicate entry 'it's SECRET' for key 'auth_user.username'\")"),
                 "IntegrityError: (1062, \"Duplicate entry for key 'auth_user.username'\")", id="mysql-duplicate-entry"),
    pytest.param(IntegrityError(1062, "Duplicate entry '{\"k\": \"SECRET\"}' for key 'x'"),
                 "IntegrityError: (1062, 'Duplicate entry for key \\'x\\'')", id="mysql-value-with-double-quotes"),
])
def test_short_error(error, text):
    """FR-FS-0: the class name and only the first line of the message, cut before DETAIL:."""
    assert short_error(error) == text


TB = "Traceback (most recent call last):\n  File \"manage.py\", line 1, in <module>\n"


@pytest.mark.parametrize("stderr, text", [
    pytest.param(TB + "psycopg.errors.UniqueViolation: duplicate key\nDETAIL:  Key (n)=(SECRET) exists.\n",
                 "psycopg.errors.UniqueViolation: duplicate key", id="postgres-detail"),
    pytest.param(TB + "psycopg.errors.UniqueViolation: duplicate key\nDETAIL:  Key (n)=(a\nSECRET) exists.\nQUERY: x\n",
                 "psycopg.errors.UniqueViolation: duplicate key", id="value-with-newline"),
    pytest.param(TB + "psycopg.errors.UniqueViolation: duplicate key\nDETALLE:  Key (n)=(SECRET)\n",
                 "psycopg.errors.UniqueViolation: duplicate key", id="translated-label"),
    pytest.param("Traceback (most recent call last):\n  File \"a\"\nValueError: first\n\nDuring handling of the above, "
                 "another exception occurred:\n\n" + TB + "RuntimeError: last\nDETAIL: SECRET\n",
                 "RuntimeError: last", id="chained-traceback"),
    pytest.param("CommandError: bad option\nDETAIL: SECRET\n", "CommandError: bad option", id="command-error"),
    pytest.param(TB + "pymysql.err.IntegrityError: (1062, \"Duplicate entry 'a\nSECRET' for key 'x'\")\n",
                 "pymysql.err.IntegrityError: (1062, \"Duplicate entry for key 'x'\")", id="mysql-value-with-newline"),
    pytest.param("some line\nOther: SECRET\n", "", id="no-traceback"),
    pytest.param("", "", id="empty"),
])
def test_short_stderr(stderr, text):
    """#331: a failed child's stderr is cut by the traceback's structure; text after the exception line never shows."""
    assert short_stderr(stderr) == text
    assert "SECRET" not in short_stderr(stderr)
