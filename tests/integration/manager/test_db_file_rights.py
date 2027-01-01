# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Requirement: the manager's database file, and what SQLite keeps beside it, is
readable by its owner only. Real SQLite files with real ACLs on Windows and
real modes elsewhere, in a folder open to others.
"""
import logging
import os
import subprocess
import threading

import pytest
from django.db.utils import ConnectionHandler

from sethlans_manager import db_file_rights, db_hooks
from shared import owner_only_acl
from shared.owner_only_restore import make_owner_only
from tests.unit.shared._data_folder_helpers import WINDOWS, override_owner, posix_only

pytestmark = pytest.mark.django_db


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The manager's data folder; every account may read a file made in it."""
    path = tmp_path / "data"
    path.mkdir()
    if WINDOWS:
        subprocess.run(["icacls", str(path), "/grant", "*S-1-1-0:(OI)(CI)R"], check=True, capture_output=True)
    else:
        path.chmod(0o755)
    monkeypatch.setenv("SETHLANS_MANAGER_DATA_DIR", str(path))
    monkeypatch.setattr(db_file_rights, "_limited", {})
    db_hooks.register_connection_hooks()
    return path


@pytest.fixture
def connect():
    """Open Django connections to a file; all closed at the end."""
    opened = []

    def open_one(path):
        connection = ConnectionHandler({"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(path)}})["default"]
        opened.append(connection)
        connection.ensure_connection()
        return connection

    yield open_one
    for connection in opened:
        connection.close()


def _run(connection, sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return cursor.fetchall()


def _private(path):
    return owner_only_acl.verify_owner_only(path)


def _files(folder):
    return {path.name: _private(path) for path in folder.iterdir()}


def _old_database(path):
    """A database made by a program that sets no rights."""
    import sqlite3

    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE t (a)")
    connection.commit()
    connection.close()
    if not WINDOWS:
        path.chmod(0o644)
    assert not _private(path)


def test_a_new_database_is_private_with_its_log(folder, connect):
    """Requirement: a database made at a first start."""
    database = folder / "db.sqlite3"
    connection = connect(database)
    assert _private(database)
    _run(connection, "CREATE TABLE t (a)")
    found = _files(folder)
    assert found["db.sqlite3"] and found["db.sqlite3-wal"]


def test_an_existing_database_is_private_before_the_first_statement(folder, connect, mocker):
    """Requirement: a database with the rights of its folder, for example copied there."""
    database = folder / "db.sqlite3"
    _old_database(database)
    seen = []
    real = db_file_rights.limit_database

    def limit(connection):
        result = real(connection)
        seen.append((_private(database), (folder / "db.sqlite3-wal").exists()))
        return result

    mocker.patch.object(db_file_rights, "limit_database", limit)
    connection = connect(database)
    assert seen == [(True, False)]
    assert _run(connection, "SELECT count(*) FROM t") == [(0,)]


def test_the_log_is_private_again_after_every_connection_was_closed(folder, connect):
    """Requirement: SQLite removes the log with the last connection and makes a new one."""
    database = folder / "db.sqlite3"
    connect(database).close()
    assert not (folder / "db.sqlite3-wal").exists()
    connection = connect(database)
    _run(connection, "CREATE TABLE t (a)")
    assert _private(folder / "db.sqlite3-wal")


def test_a_second_process_with_the_file_open_goes_on(folder, connect):
    """Requirement: a manager or a command already at work is not disturbed by the change."""
    import sqlite3

    database = folder / "db.sqlite3"
    _old_database(database)
    other = sqlite3.connect(database)
    try:
        other.execute("PRAGMA journal_mode=WAL")
        other.execute("INSERT INTO t VALUES (1)")
        other.commit()
        connection = connect(database)
        assert _private(database) and _private(folder / "db.sqlite3-wal")
        other.execute("INSERT INTO t VALUES (2)")
        other.commit()
        assert _run(connection, "SELECT count(*) FROM t") == [(2,)]
    finally:
        other.close()


@posix_only
def test_the_change_keeps_the_locks_this_process_holds(folder, connect, mocker):
    """Requirement: no descriptor of the database is opened and closed beside SQLite's own."""
    database = folder / "db.sqlite3"
    _old_database(database)
    opened = mocker.spy(os, "open")
    connect(database)
    assert _private(database)
    assert not [call for call in opened.call_args_list if str(database) in str(call.args[0])]


def test_a_database_outside_the_data_folder_is_left_alone(folder, connect, tmp_path):
    """Requirement: an administrator's own place for the database keeps its rights."""
    other = tmp_path / "data" / "elsewhere"
    other.mkdir()
    database = other / "db.sqlite3"
    _old_database(database)
    connect(database)
    assert not _private(database)


def test_a_database_of_another_account_works_as_before(folder, connect, mocker, caplog):
    """Requirement: it is not changed, neither is its log, and one warning says so."""
    database = folder / "db.sqlite3"
    _old_database(database)
    mocker.patch("shared.owner_only_restore._is_root", return_value=False)
    override_owner(mocker, "is_owned_by_current_user", {database: False})
    for _ in range(2):
        connection = connect(database)
        _run(connection, "INSERT INTO t VALUES (1)")
    assert not _private(database) and not _private(folder / "db.sqlite3-wal")
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "belongs to another account" in warnings[0]


def test_a_drive_that_takes_no_rights_works_as_before(folder, connect, mocker, caplog):
    """Requirement: one warning per process, and the database can be used."""
    database = folder / "db.sqlite3"
    _old_database(database)
    where = "shared.owner_only_acl._win_set_security" if WINDOWS else "os.chmod"
    mocker.patch(where, side_effect=PermissionError("no"))
    for _ in range(2):
        _run(connect(database), "INSERT INTO t VALUES (1)")
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1 and str(database) in warnings[0]


def test_connections_of_two_threads_limit_the_files_once(folder, mocker):
    """Requirement: no thread goes ahead before the files are limited."""
    database = folder / "db.sqlite3"
    _old_database(database)
    limit = mocker.spy(db_file_rights, "_limit_files")
    connection = mocker.Mock(settings_dict={"NAME": str(database)})
    results = []
    threads = [threading.Thread(target=lambda: results.append((db_file_rights.limit_database(connection), _private(database))))
               for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [(database, True)] * 4
    assert limit.call_count == 1


def test_private_files_are_not_written_again(folder, connect, mocker, caplog):
    """Requirement: nothing is written and nothing is logged at an ordinary start."""
    caplog.set_level(logging.INFO)
    database = folder / "db.sqlite3"
    _old_database(database)
    make_owner_only(database)
    write = mocker.spy(owner_only_acl, "_win_set_security") if WINDOWS else mocker.spy(os, "chmod")
    connect(database)
    assert not [call for call in write.call_args_list if str(call.args[0]) == str(database)]
    assert not [record for record in caplog.records if "db.sqlite3" in record.getMessage()]
