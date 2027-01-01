# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a failed wait for a worker tells about the farm: masked log ends and the manager's worker rows (#468, #669)."""
import contextlib
import sqlite3
from pathlib import Path

from shared.log_masking import mask

# How far a worker got: a row (enrolled), an approval (accepted), a boot id (its first report reached the manager).
_WORKERS_SQL = ("SELECT id, name, approval, user_id IS NOT NULL, boot_id != '', first_seen, last_seen, disabled_at"
                " FROM workers_worker ORDER BY id")


def masked_tail(text, limit):
    """The last ``limit`` characters of ``text`` without secrets; masked first, so the cut never splits one."""
    return mask(text)[-limit:]


def process_state(proc):
    """``still running`` or ``exited with code N`` for a ``Popen``."""
    code = proc.poll()
    return "still running" if code is None else f"exited with code {code}"


def enrolled_workers(database):
    """The manager's worker rows, one line each, read from its SQLite file, so also from a manager that hangs."""
    try:
        uri = Path(database).resolve().as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            rows = connection.execute(_WORKERS_SQL).fetchall()
    except (OSError, sqlite3.Error) as error:
        return f"Workers on the manager: unknown, its database cannot be read ({error})"
    if not rows:
        return "Workers on the manager: none, no enrollment was saved"
    lines = [f"  id {pk} {name!r}: {approval}, has a token account: {bool(account)}, reported: {bool(reported)}, "
             f"first seen {first}, last seen {last}, disabled at {disabled}"
             for pk, name, approval, account, reported, first, last, disabled in rows]
    return mask("\n".join(["Workers on the manager:", *lines]))
