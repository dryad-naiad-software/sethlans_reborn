# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FR-AL-1: ``settings_file.start_at_login``, the one reader of ``[launcher] start_at_login``."""
import pytest

from shared import settings_file
from tests.unit.shared._settings_env import clear_path_env, write_settings


@pytest.fixture
def ini(tmp_path, monkeypatch):
    clear_path_env(monkeypatch)
    path = tmp_path / "sethlans.ini"
    monkeypatch.setenv(settings_file.SETTINGS_FILE_ENV, str(path))
    return path


def test_missing_file_is_on(ini):
    assert settings_file.start_at_login() is True


def test_missing_key_is_on(ini):
    write_settings(ini, "[setup]\nmode = manager\n")
    assert settings_file.start_at_login() is True


@pytest.mark.parametrize("raw, expected", [("false", False), ("0", False), ("true", True), ("nonsense", True)])
def test_value_is_read(ini, raw, expected):
    write_settings(ini, f"[launcher]\nstart_at_login = {raw}\n")
    assert settings_file.start_at_login() is expected


def test_unreadable_file_is_on(ini):
    write_settings(ini, "[launcher\nstart_at_login = false\n")
    assert settings_file.start_at_login() is True


def test_given_parser_is_used_without_reading_the_file(ini):
    write_settings(ini, "[launcher]\nstart_at_login = true\n")
    parser = settings_file.new_parser()
    parser.read_string("[launcher]\nstart_at_login = false\n")
    assert settings_file.start_at_login(parser) is False
