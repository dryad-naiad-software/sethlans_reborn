# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Repeat a write transaction that met a SQLite lock (issue #118).

SQLite runs with ``transaction_mode=IMMEDIATE``, so a transaction takes the
write lock at BEGIN and waits for it up to ``busy_timeout`` (30 s).  Two
lock errors are told apart (#225):

* ``database table is locked`` (shared-cache ``SQLITE_LOCKED``) comes at
  once, ``busy_timeout`` does not wait on it: up to
  ``_SAVE_RETRY_ATTEMPTS`` tries with a doubling back-off from 50 ms
  (about 1.6 s of waiting in all);
* ``database is locked`` (``SQLITE_BUSY``) comes only after the whole
  ``busy_timeout``: no retry (``_BUSY_ATTEMPTS`` is 1), so a request is not
  held for minutes.

Each retried operation opens ``transaction.atomic(durable=True)``, so a call
inside a transaction raises: there a retry would not redo what the lock
error rolled back.  PostgreSQL and MySQL never raise these errors.
"""

import logging
import time

from django.db import OperationalError

logger = logging.getLogger(__name__)

_SAVE_RETRY_ATTEMPTS = 6
_BUSY_ATTEMPTS = 1
_SAVE_RETRY_BASE_DELAY_S = 0.05


def is_lock_error(exc):
    """Whether ``exc`` is a database lock error."""
    return "locked" in str(exc).lower()


def run_with_lock_retry(operation, job_pk):
    """Run ``operation()`` and retry it on SQLite lock errors.

    ``operation`` must be safe to repeat: it runs a whole
    ``transaction.atomic(durable=True)`` block, and a lock error rolls that
    block back before it is retried.

    Returns:
        Whatever ``operation`` returns.

    Raises:
        OperationalError: a non-lock error at once, or the last lock error
            once the tries are used up (DRF maps it to a 500).
        RuntimeError: raised by the operation's durable block when called
            inside ``transaction.atomic()``.
    """
    delay = _SAVE_RETRY_BASE_DELAY_S
    attempt = 0
    while True:
        attempt += 1
        try:
            return operation()
        except OperationalError as exc:
            if not is_lock_error(exc):
                raise
            limit = _SAVE_RETRY_ATTEMPTS if "table is locked" in str(exc).lower() else _BUSY_ATTEMPTS
            if attempt >= limit:
                raise
            logger.warning(
                "Job write for job %s hit a SQLite lock on attempt "
                "%d/%d: %s. Retrying in %.3fs.",
                job_pk, attempt, limit, exc, delay,
            )
            time.sleep(delay)
            delay *= 2
