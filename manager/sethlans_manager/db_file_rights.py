# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The database file is readable by its owner only.

Only for the SQLite file directly in the manager's data folder; a file an
administrator keeps elsewhere, a link and a file of another account keep
their rights. Called by ``db_hooks`` for each new connection, so it holds in
every process: the manager, its migrations and ``--manage`` commands.

* The first connection of a process, before its first statement: the
  database and the files SQLite keeps beside it.
* On Windows also the write-ahead log after each connect, because SQLite
  makes a new one whenever no connection was open. On POSIX it takes the
  mode of the database itself.

Nothing here stops a start: where the rights cannot be set, one warning is
logged per process and everything goes on as before.
"""
import os
import threading
from pathlib import Path
from typing import Dict, Optional

from shared.frozen_paths import get_data_dir
from shared.owner_only_restore import restore_owner_only

_BESIDE = ("-wal", "-shm", "-journal")
_lock = threading.Lock()  # held while the files are limited, so no other thread's connection goes ahead
_limited: Dict[str, Optional[Path]] = {}  # database name -> its path once owner-only, None when left alone


def limit_database(connection) -> Optional[Path]:
    """Limit the files of ``connection``'s database, once per process; its path when it is owner-only."""
    name = str(connection.settings_dict.get("NAME") or "")
    with _lock:
        if name not in _limited:
            _limited[name] = _limit_files(name)
        return _limited[name]


def _limit_files(name: str) -> Optional[Path]:
    path = Path(name)
    if not _in_data_folder(path) or not restore_owner_only(path, in_use=True):
        return None
    for suffix in _BESIDE:
        restore_owner_only(_beside(path, suffix), in_use=True, quiet=True)
    return path


def _in_data_folder(path: Path) -> bool:
    if not path.is_absolute():  # also ":memory:" and "file:" names
        return False
    try:
        folder = get_data_dir("manager")
    except (OSError, ValueError):
        return False
    return os.path.normcase(os.path.abspath(path.parent)) == os.path.normcase(os.path.abspath(folder))


def _beside(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def limit_new_log(database: Path, cursor) -> None:
    """Windows: limit the write-ahead log of ``database``; this connection may just have made it."""
    if os.name != "nt":
        return
    cursor.execute("SELECT 1 FROM sqlite_master LIMIT 1;").fetchall()  # a database new to WAL has no log before a read
    restore_owner_only(_beside(database, "-wal"), in_use=True, quiet=True)
