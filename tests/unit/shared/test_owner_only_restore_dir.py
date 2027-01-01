# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Requirement (#939): a folder of Sethlans's own that was copied back from a backup is
owner-only again after a start, so the next starts do not warn about it. Real ACLs on
Windows, real modes elsewhere.
"""
import logging
import os

import pytest

from shared import owner_only_acl, owner_only_restore as restore, settings_file_io
from tests.unit.shared._data_folder_helpers import WINDOWS, make_link, override_owner, own_dir


@pytest.fixture(autouse=True)
def _log(caplog, monkeypatch):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(settings_file_io, "_warned_loose_dirs", set())


@pytest.fixture
def copied(tmp_path):
    """``setup`` with a file in it, as a copy leaves it: only the rights of the folder above."""
    folder = own_dir(tmp_path / "settings") / "setup"
    folder.mkdir()
    (folder / "kept.json").write_text("{}", encoding="utf-8")
    if not WINDOWS:
        folder.chmod(0o755)
    assert not owner_only_acl.verify_owner_only(folder)
    return folder


def _levels(caplog):
    return [record.levelno for record in caplog.records]


def test_a_copied_back_folder_is_put_right_once(copied, caplog):
    """Requirement: one info line at the first start, nothing at the next, no warning at either."""
    for _start in range(2):
        assert restore.restore_owner_only_dir(copied) is True
        settings_file_io.ensure_owner_only_dir(copied)
    assert owner_only_acl.verify_owner_only(copied)
    assert (copied / "kept.json").read_text(encoding="utf-8") == "{}"
    assert _levels(caplog) == [logging.INFO]


def test_a_failure_is_one_warning(copied, mocker, caplog):
    """Requirement: no start stops over it, and the later use of the folder does not warn again."""
    mocker.patch("shared.owner_only_acl._win_set_security" if WINDOWS else "os.fchmod",
                 side_effect=PermissionError("no"))
    assert restore.restore_owner_only_dir(copied) is False
    settings_file_io.ensure_owner_only_dir(copied)
    assert _levels(caplog) == [logging.WARNING]
    assert f"Could not limit {copied}" in caplog.text


def test_a_folder_of_another_account_is_left_alone(copied, mocker, caplog):
    """Requirement: only a folder this account owns is changed, root included."""
    override_owner(mocker, "is_owned_by_current_user", {copied: False})
    mocker.patch.object(restore, "_is_root", return_value=True)
    assert restore.restore_owner_only_dir(copied) is False
    assert not owner_only_acl.verify_owner_only(copied)
    assert _levels(caplog) == [logging.WARNING]


def test_a_link_to_a_folder_is_never_followed(copied, tmp_path, caplog):
    """Requirement: neither the link nor the folder it points to is changed."""
    link = make_link(tmp_path / "link", copied)
    assert restore.restore_owner_only_dir(link) is False
    assert not owner_only_acl.verify_owner_only(copied)
    assert not caplog.records


def test_a_missing_folder_is_nothing_to_report(tmp_path, caplog):
    """Requirement: a first start makes the folder later and logs nothing here."""
    assert restore.restore_owner_only_dir(tmp_path / "setup") is False
    assert not os.path.lexists(tmp_path / "setup") and not caplog.records
