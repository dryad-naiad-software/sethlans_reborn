# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Requirement: a secret file copied back from a backup, which has only the rights
of the folder it landed in, is owner-only again after a start; nothing else is
touched and no failure stops the start. Real ACLs on Windows, real modes elsewhere.
"""
import logging
import os
import stat
import subprocess

import pytest

from shared import owner_only_acl, owner_only_restore as restore
from shared.settings_file_io import make_owner_only
from tests.unit.shared._data_folder_helpers import WINDOWS, override_owner, posix_only, windows_only

EVERYONE = "S-1-1-0"


def _loose_file(path):
    """A file every account may read, as in a folder open to all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("secret-content", encoding="utf-8")
    if WINDOWS:
        _icacls(path, "/grant", f"*{EVERYONE}:R")
    else:
        path.chmod(0o644)
    return path


def _icacls(path, *args):
    subprocess.run(["icacls", str(path), *args], check=True, capture_output=True)


def _rights(path):
    return owner_only_acl._win_read_security(str(path)) if WINDOWS else stat.S_IMODE(path.stat().st_mode)


@pytest.fixture(autouse=True)
def _info_log(caplog):
    caplog.set_level(logging.INFO, logger=restore.__name__)


def test_a_file_others_can_read_is_owner_only_again(tmp_path):
    """Requirement: the copied-back file gets the rights it had when written, content unchanged."""
    path = _loose_file(tmp_path / "secret_key")
    assert not owner_only_acl.verify_owner_only(path)
    restore.restore_owner_only(path)
    assert owner_only_acl.verify_owner_only(path)
    assert path.read_text(encoding="utf-8") == "secret-content"


def test_a_file_with_the_right_rights_is_not_written_and_not_logged(tmp_path, mocker, caplog):
    """Requirement: nothing happens at an ordinary start."""
    path = _loose_file(tmp_path / "secret_key")
    make_owner_only(path)
    write = mocker.patch.object(restore, "make_owner_only") if WINDOWS else mocker.patch("os.fchmod")
    restore.restore_owner_only(path)
    write.assert_not_called()
    assert not caplog.records


@windows_only
def test_rights_for_the_user_alone_are_fine(tmp_path, mocker):
    """Requirement: secret_key as the manager writes it (the user alone, no SYSTEM) is not written again."""
    path = _loose_file(tmp_path / "secret_key")
    make_owner_only(path)
    _icacls(path, "/remove", "*S-1-5-18")
    write = mocker.patch.object(restore, "make_owner_only")
    restore.restore_owner_only(path)
    write.assert_not_called()


def test_a_file_of_another_account_is_not_changed(tmp_path, mocker, caplog):
    """Requirement: only files that pass the owner check are changed; the log says so once, without the content."""
    path = _loose_file(tmp_path / "sethlans.ini")
    before = _rights(path)
    mocker.patch.object(restore, "_is_root", return_value=False)
    override_owner(mocker, "is_owned_by_current_user", {path: False})
    restore.restore_owner_only(path)
    assert _rights(path) == before
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert f"{path} belongs to another account" in caplog.text
    assert "secret-content" not in caplog.text


@pytest.fixture
def foreign_as_root(tmp_path, mocker):
    """A loose file of another account, seen by root (the real one where the tests run as root)."""
    path = _loose_file(tmp_path / "secret_key")
    if os.geteuid() == 0:
        os.chown(path, 65534, -1)
    else:
        mocker.patch.object(restore, "_is_root", return_value=True)
        override_owner(mocker, "is_owned_by_current_user", {path: False})
    return path


@posix_only
def test_root_limits_a_file_of_another_account_to_its_owner(foreign_as_root, caplog):
    """Requirement: root gives the file its rights back without a warning, and the owner stays the same."""
    owner = foreign_as_root.stat().st_uid
    assert restore.restore_owner_only(foreign_as_root) is True
    assert (_rights(foreign_as_root), foreign_as_root.stat().st_uid) == (0o600, owner)
    assert [record.levelno for record in caplog.records] == [logging.INFO]


@posix_only
def test_root_leaves_a_database_of_another_account_alone(foreign_as_root, caplog):
    """Requirement: a file in use by another account's database keeps its rights; one warning says so."""
    assert restore.restore_owner_only(foreign_as_root, in_use=True) is False
    assert _rights(foreign_as_root) == 0o644
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


@pytest.mark.parametrize("in_use", [False, True])
def test_a_drive_that_accepts_the_change_and_ignores_it_is_one_warning(tmp_path, mocker, caplog, in_use):
    """Requirement: the log never says a file was limited when it was not."""
    path = _loose_file(tmp_path / "secret_key")
    if WINDOWS:
        mocker.patch.object(owner_only_acl, "_win_set_security")
    else:
        mocker.patch("os.chmod" if in_use else "os.fchmod")
    assert restore.restore_owner_only(path, in_use=in_use) is False
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert f"Could not limit {path}" in caplog.text


def test_a_link_is_never_followed(tmp_path):
    """Requirement: neither the link nor the file it points to is changed."""
    target = _loose_file(tmp_path / "elsewhere")
    link = tmp_path / "secret_key"
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("this account may not make symbolic links")
    before = _rights(target)
    restore.restore_owner_only(link)
    assert _rights(target) == before


def test_a_failure_is_one_warning_without_the_content(tmp_path, mocker, caplog):
    """Requirement: rights that cannot be set never stop a start."""
    path = _loose_file(tmp_path / "secret_key")
    where = "shared.owner_only_acl._win_set_security" if WINDOWS else "os.fchmod"
    mocker.patch(where, side_effect=PermissionError("no"))
    restore.restore_owner_only(path)
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert str(path) in caplog.text
    assert "secret-content" not in caplog.text


def test_a_missing_file_is_nothing_to_report(tmp_path, caplog):
    """Requirement: a first start, before the files exist, logs nothing."""
    restore.restore_owner_only(tmp_path / "gone")
    assert not caplog.records


@pytest.mark.parametrize("inside", [True, False])
def test_only_a_settings_file_in_the_settings_folder_is_changed(tmp_path, monkeypatch, inside):
    """Requirement: a sethlans.ini an administrator keeps elsewhere keeps its rights.

    Both variables are set in both cases, as the launcher sets them for its children.
    """
    folder = tmp_path / "settings"
    path = _loose_file((folder if inside else tmp_path / "shared") / "sethlans.ini")
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(folder))
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(path))
    restore.restore_settings_file()
    assert owner_only_acl.verify_owner_only(path) is inside
