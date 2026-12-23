# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.remove_data` (FR-IN-5).

``shared.data_removal`` itself (what is removed and what is refused) is tested in
``tests/unit/shared`` and ``tests/integration/shared``; here it is mocked. Refused while
Sethlans runs is the integration test ``test_unattended_integration``.
"""

from __future__ import annotations

import json
import logging
import os
import shutil

import pytest

from launcher import child_env, remove_data
from launcher.account_check import SYSTEM_REFUSED
from launcher.login_start import result as login_result
from shared import data_removal
from shared.data_removal import Removal
from shared.launcher_names import LAUNCHER_LOCK_NAME


@pytest.fixture
def removal(mocker, settings_dir):
    """A Sethlans settings folder (``sethlans.ini``), the lock free, ``remove_data`` mocked."""
    settings_dir.mkdir()
    (settings_dir / "sethlans.ini").write_text("[setup]\nversion = 1\n", encoding="utf-8")
    mocker.patch.object(remove_data, "system_refusal", return_value=None)
    m = mocker.MagicMock()
    m.order = []
    m.lock = mocker.patch.object(remove_data, "acquire_single_instance_lock",
                                 side_effect=lambda folder: m.order.append("lock") or object())
    m.release = mocker.patch.object(remove_data, "release_lock", side_effect=lambda lock: m.order.append(
        "release, lock file " + ("there" if (settings_dir / LAUNCHER_LOCK_NAME).exists() else "gone")))
    m.remove = mocker.patch.object(remove_data.data_removal, "remove_data", return_value=Removal([], []))
    return m


def _ini(settings_dir, data_dir: str) -> None:
    (settings_dir / "sethlans.ini").write_text(f"[paths]\ndata_dir = {data_dir}\n", encoding="utf-8")


def test_absolute_folders_go_to_remove_data_under_the_lock(removal, settings_dir, tmp_path):
    """FR-IN-5, 8a re-review: the settings folder and [paths] data_dir are passed as absolute,
    normalised paths, while the launcher's lock is held; its lock file is kept out of it."""
    _ini(settings_dir, str(tmp_path / "x" / ".." / "data"))

    assert remove_data.run() == 0

    removal.remove.assert_called_once_with(settings_dir, tmp_path / "data", keep_settings_names=(LAUNCHER_LOCK_NAME,))
    assert all(os.path.isabs(path) for path in removal.remove.call_args.args)
    assert removal.order[0] == "lock" and removal.order[1].startswith("release")


def test_no_data_dir_means_the_settings_folder_holds_the_data(removal, settings_dir):
    """FR-IN-5: with no [paths] data_dir the data is in the settings folder (the default)."""
    assert remove_data.run() == 0
    assert removal.remove.call_args.args == (settings_dir, None)


@pytest.mark.parametrize("linked, why", [(True, remove_data.LINKED), (False, remove_data.NO_SIGN)],
                         ids=["linked", "no-sethlans-sign"])
def test_a_linked_or_foreign_folder_is_refused_before_anything_is_read_or_locked(
        removal, mocker, settings_dir, tmp_path, capsys, linked, why):
    """8c review item 1 (blocking) and item 9: a settings folder that is a link or junction is
    refused whole, its sethlans.ini (and the data folder it names) never read; a folder with
    no Sethlans sign is refused before a lock file could be left in it; exit 1."""
    _ini(settings_dir, str(tmp_path / "data"))
    if not linked:
        (settings_dir / "sethlans.ini").unlink()
    mocker.patch.object(remove_data, "is_link", return_value=linked)
    read = mocker.patch.object(remove_data.settings_file, "read_settings")

    assert remove_data.run() == 1

    removal.remove.assert_not_called()
    removal.lock.assert_not_called()
    read.assert_not_called()
    assert f"[LEFT] {settings_dir}: {why}" in capsys.readouterr().out


def test_a_relative_data_dir_removes_nothing(removal, settings_dir, capsys):
    """FR-IN-5: an unusable [paths] data_dir removes nothing (a later run still finds the
    data folder) and is listed as left; exit 1."""
    _ini(settings_dir, "relative/data")

    assert remove_data.run() == 1

    removal.remove.assert_not_called()
    assert "[LEFT]" in capsys.readouterr().out


@pytest.mark.parametrize("case, expected", [
    pytest.param("system", 2, id="system-refused"),
    pytest.param("no-folder", 0, id="no-settings-folder"),
    pytest.param("a-file", 2, id="settings-path-is-a-file"),
    pytest.param("relative-env", 2, id="relative-settings-dir"),
])
def test_runs_refused_or_with_nothing_to_do(mocker, monkeypatch, settings_dir, case, expected):
    """FR-IN-1/-5, 8c review item 10: SYSTEM, a settings path that is a file and a relative
    SETHLANS_SETTINGS_DIR are refused with exit 2; no settings folder is nothing to remove
    (exit 0); none takes the lock."""
    mocker.patch.object(remove_data, "system_refusal", return_value=SYSTEM_REFUSED if case == "system" else None)
    if case == "a-file":
        settings_dir.write_bytes(b"x")
    if case == "relative-env":
        monkeypatch.setenv("SETHLANS_SETTINGS_DIR", "relative/settings")
    lock = mocker.patch.object(remove_data, "acquire_single_instance_lock")

    assert remove_data.run() == expected

    lock.assert_not_called()


@pytest.mark.parametrize("left, expected", [
    pytest.param([], 0, id="all-removed"),
    pytest.param([("f", data_removal.FOREIGN), ("d", data_removal.KEPT)], 0, id="only-foreign-files-stay"),
    pytest.param([("f", data_removal.FOREIGN), ("x", "could not be removed (in use)")], 1, id="a-failure"),
    pytest.param([("d", "owned by another account, so nothing in it was removed")], 1, id="a-refusal"),
])
def test_exit_code_and_what_was_left(capsys, left, expected):
    """FR-IN-5: what stayed is listed with why; exit 1 only for a failure or a refusal."""
    assert remove_data.report(Removal(["gone"], list(left))) == expected

    out = capsys.readouterr().out
    assert "Removed: gone" in out
    assert all(f"[LEFT] {path}: {why}" in out for path, why in left)


@pytest.mark.parametrize("windows, at_release", [(False, "gone"), (True, "there")], ids=["posix", "windows"])
def test_the_lock_file_goes_last(removal, mocker, settings_dir, windows, at_release):
    """8c review item 2: on POSIX the lock file is unlinked while the lock is still held (no
    launcher can take a new one meanwhile); on Windows, where an open file cannot be deleted,
    just after. Then the emptied settings folder goes."""
    mocker.patch.object(remove_data, "WINDOWS", windows)
    lock_file = settings_dir / LAUNCHER_LOCK_NAME

    def cleared(settings, data, keep_settings_names):
        (settings_dir / "sethlans.ini").unlink()
        lock_file.write_bytes(b"")
        return Removal([settings_dir / "sethlans.ini"], [(settings_dir, data_removal.KEPT),
                                                         (lock_file, data_removal.FOREIGN)])

    removal.remove.side_effect = cleared

    assert remove_data.run() == 0

    assert removal.order == ["lock", f"release, lock file {at_release}"]
    assert not settings_dir.exists()


def test_the_result_file_holds_what_was_removed_and_left(removal, settings_dir, tmp_path):
    """8c review item 5, FR-IN-5: windowed builds print nothing, so the uninstaller reads the
    result file: removed, left with why, and the errors."""
    removal.remove.return_value = Removal([settings_dir / "logs"], [(settings_dir / "x", "could not be removed")])

    assert remove_data.run(str(tmp_path / "r.json")) == 1

    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8")) == {
        "ok": False, "removed": [str(settings_dir / "logs")], "left": [[str(settings_dir / "x"), "could not be removed"]],
        "errors": [f"{settings_dir / 'x'}: could not be removed"]}


def test_the_login_entry_is_removed_and_listed_with_the_rest(removal, mocker, monkeypatch, settings_dir, capsys):
    """FR-AL-7: remove data takes the account's login entry too and lists it among the removed."""
    where = "HKEY_CURRENT_USER\\Run\\Sethlans"
    monkeypatch.setattr(child_env, "_launched_with_custom", True)
    apply = mocker.patch.object(remove_data.login_start, "apply", return_value=login_result.removed(where))
    removal.remove.return_value = Removal([settings_dir / "logs"], [])
    result_file = settings_dir.parent / "result.json"

    assert remove_data.run(str(result_file)) == 0

    apply.assert_called_once_with(False, custom_location=True)
    assert f"Removed: {where}" in capsys.readouterr().out
    assert where in json.loads(result_file.read_text(encoding="utf-8"))["removed"]


def test_the_login_entry_goes_even_with_no_settings_folder(mocker, settings_dir, capsys):
    """FR-AL-7: with no settings folder the login entry is still removed and reported, exit 0."""
    mocker.patch.object(remove_data, "system_refusal", return_value=None)
    mocker.patch.object(remove_data.login_start, "apply", return_value=login_result.removed("the entry"))

    assert remove_data.run() == 0

    assert "Removed: the entry" in capsys.readouterr().out


def test_a_login_entry_that_cannot_be_removed_is_left_and_fails_the_run(removal, mocker, capsys):
    """FR-AL-7: a failure removing the entry is listed as left, exit 1."""
    mocker.patch.object(remove_data.login_start, "apply",
                        return_value=login_result.Result(login_result.FAILED, "Could not set start at login: denied"))

    assert remove_data.run() == 1

    assert "[LEFT] the login entry: Could not remove the start-at-login entry: denied" in capsys.readouterr().out


def test_a_running_sethlans_keeps_its_login_entry(removal, mocker):
    """FR-AL-7: refused while Sethlans runs: the entry is not touched either."""
    removal.lock.side_effect = None
    removal.lock.return_value = None
    apply = mocker.patch.object(remove_data.login_start, "apply")

    assert remove_data.run() == 2

    apply.assert_not_called()


@pytest.mark.parametrize("case, code", [("linked", 1), ("not-a-folder", 2)])
def test_a_refused_settings_folder_still_loses_the_login_entry(removal, mocker, settings_dir, capsys, case, code):
    """FR-AL-7: a link or a settings path that is no folder is refused whole, but the account's login
    entry (which lives elsewhere) is still removed and reported."""
    if case == "linked":
        mocker.patch.object(remove_data, "is_link", return_value=True)
    else:
        shutil.rmtree(settings_dir)
        settings_dir.write_bytes(b"x")
    mocker.patch.object(remove_data.login_start, "apply", return_value=login_result.removed("the entry"))

    assert remove_data.run() == code

    assert "Removed: the entry" in capsys.readouterr().out


def test_nothing_is_removed_while_the_recorded_launcher_runs(removal, mocker, settings_dir, capsys):
    """#610: the lock was free, but the launcher on record still runs: refused like a held lock."""
    take_over = mocker.patch.object(remove_data.leftovers, "take_over", return_value=None)

    assert remove_data.run() == 2

    assert remove_data.RUNNING in capsys.readouterr().out
    removal.remove.assert_not_called()
    take_over.assert_called_once_with(settings_dir, report=print, persist=False)


def test_the_clean_up_log_never_reaches_the_terminal(monkeypatch, capsys):
    """#610: this command sets up no logging, and Python then prints warnings bare on stderr; the ones
    of the clean-up name PIDs, and the uninstaller shows them."""
    log = logging.getLogger(remove_data.leftovers.__name__)
    monkeypatch.setattr(log, "propagate", False)  # pytest's own handlers sit above it

    log.warning("Ending the manager (pid %s)", 4321)

    assert capsys.readouterr().err == ""
