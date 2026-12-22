# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A set ``SETHLANS_DB_PASSWORD_FILE`` that cannot be read stops startup (issue #383)."""

import configparser
import logging
import os

import pytest

from sethlans_manager import db_secrets
from sethlans_manager.db_config import build_database_config
from sethlans_manager.db_secrets import DatabaseSecretError
from sethlans_manager.setup_mode import fields, validate
from tests.db_env import clear_db_env

VAR = "SETHLANS_DB_PASSWORD_FILE"


@pytest.fixture(autouse=True)
def _postgres_env(monkeypatch):
    clear_db_env(monkeypatch)
    monkeypatch.setenv("SETHLANS_DB_ENGINE", "postgresql")


def _password():
    config = configparser.ConfigParser()
    config.read_dict({"database": {"password": "from-ini"}})
    return build_database_config(config)["default"]["PASSWORD"]


def _refusal(path):
    with pytest.raises(DatabaseSecretError) as info:
        _password()
    message = str(info.value)
    assert VAR in message
    assert str(path) in message
    return message


def test_set_and_present_reads_the_file(tmp_path, monkeypatch):
    """#383: a readable secret file supplies the password."""
    secret = tmp_path / "pw"
    secret.write_text("from-file\n")
    monkeypatch.setenv(VAR, str(secret))
    assert _password() == "from-file"


def test_set_and_missing_is_an_error(tmp_path, monkeypatch):
    """#383: a missing file stops startup instead of using the ini value."""
    missing = tmp_path / "nope"
    monkeypatch.setenv(VAR, str(missing))
    assert "cannot be read" in _refusal(missing)


def test_set_to_a_folder_is_an_error(tmp_path, monkeypatch):
    """#383: a folder is not a secret file."""
    monkeypatch.setenv(VAR, str(tmp_path))
    assert "is not a file" in _refusal(tmp_path)


def test_missing_file_is_an_error_even_with_the_password_variable(tmp_path, monkeypatch):
    """#383: a set ``_FILE`` path is checked although ``SETHLANS_DB_PASSWORD`` wins."""
    missing = tmp_path / "nope"
    monkeypatch.setenv("SETHLANS_DB_PASSWORD", "from-env")
    monkeypatch.setenv(VAR, str(missing))
    _refusal(missing)


def test_unreadable_file_is_an_error(tmp_path, monkeypatch):
    """#383: a file that cannot be opened names the variable and the path."""
    secret = tmp_path / "pw"
    secret.write_text("s3cret")
    monkeypatch.setenv(VAR, str(secret))

    def _refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(db_secrets.os, "open", _refuse)
    assert "s3cret" not in _refusal(secret)


def test_a_device_is_refused_after_the_open(monkeypatch):
    """#383: the open file must be a regular file."""
    monkeypatch.setenv(VAR, os.devnull)
    assert "is not a file" in _refusal(os.devnull)


def test_not_text_keeps_no_reference_to_the_content(tmp_path, monkeypatch):
    """#383: the decode error, which holds the file's bytes, is not reachable."""
    secret = tmp_path / "pw"
    secret.write_bytes(b"s3cret\xff")
    monkeypatch.setenv(VAR, str(secret))
    with pytest.raises(DatabaseSecretError) as info:
        _password()
    message = str(info.value)
    assert VAR in message and str(secret) in message
    assert "s3cret" not in message and "0xff" not in message
    assert info.value.__context__ is None
    assert info.value.__cause__ is None


def test_exactly_the_limit_is_accepted(tmp_path, monkeypatch):
    """#383: a secret of 8 KiB is still read."""
    secret = tmp_path / "pw"
    secret.write_bytes(b"a" * 8192)
    monkeypatch.setenv(VAR, str(secret))
    assert _password() == "a" * 8192


def test_over_the_limit_is_refused(tmp_path, monkeypatch):
    """#383: the read is bounded."""
    secret = tmp_path / "pw"
    secret.write_bytes(b"a" * 8193)
    monkeypatch.setenv(VAR, str(secret))
    assert "is larger than 8 KiB" in _refusal(secret)


def test_a_byte_order_mark_is_not_part_of_the_password(tmp_path, monkeypatch):
    """#383: PowerShell 5 writes UTF-8 with a BOM."""
    secret = tmp_path / "pw"
    secret.write_bytes(b"\xef\xbb\xbffrom-file\r\n")
    monkeypatch.setenv(VAR, str(secret))
    assert _password() == "from-file"


def test_url_with_a_file_variable_warns_without_values(tmp_path, monkeypatch, caplog):
    """#383: the ignored ``_FILE`` variable is named, once, and no value is logged."""
    secret = tmp_path / "pw"
    secret.write_text("s3cret")
    monkeypatch.setattr(db_secrets, "_url_warning_logged", False)
    monkeypatch.setenv("SETHLANS_DATABASE_URL", "postgres://u:urlpass@h/db")
    monkeypatch.setenv(VAR, str(secret))
    with caplog.at_level(logging.WARNING, logger=db_secrets.__name__):
        assert _password() == "urlpass"
        _password()
    [message] = [r.getMessage() for r in caplog.records if r.name == db_secrets.__name__]
    assert VAR in message
    assert not any(value in message for value in ("s3cret", "urlpass", str(secret)))


@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_unset_keeps_the_fallback(monkeypatch, value):
    """#383: without the variable the settings file value is still used."""
    if value is not None:
        monkeypatch.setenv(VAR, value)
    assert _password() == "from-ini"


def test_setup_page_shows_it_as_a_database_error(tmp_path, monkeypatch):
    """#383: setup mode answers with the message instead of crashing."""
    missing = tmp_path / "nope"
    monkeypatch.setenv(VAR, str(missing))
    errors = fields.Errors()
    assert validate._check_database({"engine": "postgresql"}, tmp_path, "admin", errors) is None
    [message] = errors.by_field["database"]
    assert VAR in message and str(missing) in message
