# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FR-IN-5 / AC-18: ``shared.data_removal.remove_data`` paths.

Fake trees under ``tmp_path``; the folder checks of ``shared.data_folder_rules``,
the owner check and the changeable-by-others check are mocked to pass
unless a case says otherwise. The real checks run in
``tests/integration/shared/test_data_removal_tree.py``.
"""
import os
from pathlib import Path

import pytest

from shared import data_removal
from shared.data_removal import FOREIGN, HOLDS_ROOT, KEPT, MARKER_KEPT, Removal, remove_data
from tests.unit.shared._data_folder_helpers import make_link

SETTINGS_FILES = (
    "sethlans.ini", "sethlans.ini.lock", ".launcher.lock", "setup/setup_token", "logs/launcher.log",
    "manager/tls/manager.key", "worker/config.json", ".quit_requested",
    "topology.json", ".setup_complete", "wizard/state.json", "pending_setup.json",
)
NO_MARKER = "has no .sethlans-data marker, so nothing in it was removed"


@pytest.fixture(autouse=True)
def checks_pass(mocker):
    mocker.patch.object(data_removal, "location_problems", return_value=[])
    mocker.patch.object(data_removal, "parent_problems", return_value=[])
    mocker.patch.object(data_removal, "_changeable_by_others", return_value=[])
    return mocker.patch.object(data_removal.owner_only_acl, "is_owned_by_current_user", return_value=True)


def _tree(root: Path, *files: str) -> Path:
    for rel in files:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    return root


def test_default_layout_removes_every_known_name_and_the_folder(tmp_path):
    """FR-IN-5 / FR-SM-7: with the data folder = the settings folder, all Sethlans names go, then the folder."""
    root = _tree(tmp_path / "Sethlans", *SETTINGS_FILES, "manager/db.sqlite3", ".sethlans-data")
    result = remove_data(root, root)
    assert result.left == []
    assert not root.exists()
    assert {path.name for path in result.removed} == {Path(rel).parts[0] for rel in SETTINGS_FILES} | {
        ".sethlans-data", "Sethlans"}


def test_foreign_file_keeps_the_folder_and_is_listed(tmp_path):
    """AC-18: a foreign file stays, and so does its folder; both are listed as left."""
    root = _tree(tmp_path / "Sethlans", "sethlans.ini", "manager/db.sqlite3", ".sethlans-data", "notes.txt")
    result = remove_data(root)
    assert sorted(os.listdir(root)) == ["notes.txt"]
    assert result.left == [(root, KEPT), (root / "notes.txt", FOREIGN)]


def test_separate_data_folder_and_settings_folder(tmp_path):
    """AC-18: manager/, worker/ and the marker leave the data folder; the settings folder goes whole."""
    data = _tree(tmp_path / "data", "manager/db.sqlite3", "worker/tools/blender.zip", ".sethlans-data", "notes.txt")
    settings = _tree(tmp_path / "Sethlans", "sethlans.ini", "manager/secret_key", "worker/config.json")
    result = remove_data(settings, data)
    assert sorted(os.listdir(data)) == ["notes.txt"]
    assert not settings.exists()
    assert result.left == [(data, KEPT), (data / "notes.txt", FOREIGN)]
    assert settings in result.removed and data / ".sethlans-data" in result.removed


def test_data_folder_without_the_marker_is_left_alone(tmp_path):
    """FR-IN-5: no ``.sethlans-data`` marker, nothing in the data folder is removed."""
    data = _tree(tmp_path / "data", "manager/db.sqlite3")
    settings = _tree(tmp_path / "Sethlans", "sethlans.ini")
    result = remove_data(settings, data)
    assert (data / "manager" / "db.sqlite3").exists()
    assert result.left == [(data, NO_MARKER)]
    assert not settings.exists()


@pytest.mark.parametrize("marker", [True, False], ids=["data-marked", "data-unmarked"])
def test_name_holding_the_other_folder_is_kept(tmp_path, marker):
    """FR-IN-5: a data folder inside a settings name (``<settings>/manager``), planned or refused, stays."""
    settings = _tree(tmp_path / "Sethlans", "sethlans.ini")
    data = _tree(settings / "manager", "manager/db.sqlite3", "holiday.jpg", *([".sethlans-data"] if marker else []))
    result = remove_data(settings, data)
    assert (data / "holiday.jpg").exists()
    assert (data / "manager" / "db.sqlite3").exists() is not marker
    assert not (settings / "sethlans.ini").exists()
    if marker:
        assert result.left == [(data, HOLDS_ROOT), (data / "holiday.jpg", FOREIGN), (settings, KEPT)]
    else:
        assert result.left == [(data, NO_MARKER), (settings, KEPT)]


def test_name_holding_the_other_folder_is_found_by_its_resolved_path(tmp_path):
    """FR-IN-5: the guard compares resolved forms too, so another spelling of the folder is caught."""
    settings = _tree(tmp_path / "Sethlans", "sethlans.ini")
    _tree(settings / "worker" / "data", ".sethlans-data", "holiday.jpg")
    alias = make_link(tmp_path / "alias", settings)  # junction on Windows: no privilege needed
    result = remove_data(settings, alias / "worker" / "data")
    assert (settings / "worker" / "data" / "holiday.jpg").exists()
    assert (settings / "worker", HOLDS_ROOT) in result.left


@pytest.mark.parametrize("refusal", ["system", "link", "owner", "others", "no-sign"])
def test_refused_folder_is_not_touched(tmp_path, mocker, checks_pass, refusal):
    """FR-IN-5: a system, linked, foreign, changeable-by-others or unmarked settings folder is refused whole."""
    root = _tree(tmp_path / "Sethlans", "logs/launcher.log", *([] if refusal == "no-sign" else ["sethlans.ini"]))
    if refusal == "system":
        mocker.patch.object(data_removal, "location_problems", return_value=[f"{root} is inside a system folder (/usr)"])
        reason = f"refused, nothing in it was removed: {root} is inside a system folder (/usr)"
    elif refusal == "link":
        real = data_removal.is_link
        mocker.patch.object(data_removal, "is_link", side_effect=lambda path: path == root or real(path))
        reason = "a link or junction, so nothing in it was removed"
    elif refusal == "owner":
        checks_pass.return_value = False
        reason = "owned by another account, so nothing in it was removed"
    elif refusal == "others":
        problem = f"The folder {root} can be changed by Users."
        mocker.patch.object(data_removal, "_changeable_by_others", return_value=[problem])
        reason = f"refused, nothing in it was removed: {problem}"
    else:
        reason = "has no Sethlans settings file, marker or setup state, so nothing in it was removed"
    assert remove_data(root) == Removal([], [(root, reason)])
    assert (root / "logs" / "launcher.log").exists()


@pytest.mark.parametrize("name", ["setup_token", "launcher_children.json"])
def test_setup_state_alone_marks_a_settings_folder(tmp_path, name):
    """FR-IN-5, #610: a settings folder whose setup never finished is still Sethlans's: only the setup token
    is there, or, after a failed unattended setup, only the launcher's record of its children."""
    root = _tree(tmp_path / "Sethlans", f"setup/{name}", "logs/setup-start.log")
    assert remove_data(root).left == [] and not root.exists()


def test_relative_folder_is_refused():
    """FR-IN-5: a relative folder is never resolved against the working folder."""
    root = Path("Sethlans")
    assert remove_data(root) == Removal([], [(root, "not an absolute path, so nothing in it was removed")])


def test_missing_folders_remove_nothing(tmp_path):
    """FR-IN-5: nothing to remove is not an error."""
    assert remove_data(tmp_path / "Sethlans", tmp_path / "data") == Removal([], [])


def test_entry_that_cannot_be_removed_keeps_the_marker_and_the_folder(tmp_path, mocker):
    """FR-IN-5: what could not go is listed; the marker stays so a second run still finds the folder."""
    root = _tree(tmp_path / "Sethlans", "sethlans.ini", "topology.json", ".sethlans-data")
    stuck = root / "sethlans.ini"
    real_unlink = os.unlink

    def unlink(path, *args, **kwargs):
        if Path(path) == stuck:
            raise PermissionError(13, "in use")
        return real_unlink(path, *args, **kwargs)

    mocker.patch.object(data_removal.os, "unlink", side_effect=unlink)
    result = remove_data(root)
    assert result.left == [(stuck, "could not be removed (permission denied)"),
                           (root / ".sethlans-data", MARKER_KEPT), (root, KEPT)]
    assert not (root / "topology.json").exists()


def test_folder_removed_only_in_part_is_listed(tmp_path, mocker):
    """FR-IN-5: a folder ``rmtree`` could not finish is listed with the first failure."""
    root = _tree(tmp_path / "Sethlans", "sethlans.ini", "manager/tls/manager.key")

    def rmtree(path, onexc):
        onexc(os.unlink, str(Path(path) / "tls" / "manager.key"), PermissionError(13, "in use"))

    mocker.patch.object(data_removal.shutil, "rmtree", side_effect=rmtree)
    result = remove_data(root)
    key = root / "manager" / "tls" / "manager.key"
    assert result.left == [(root / "manager", f"could not be removed completely (permission denied: {key})"),
                           (root, KEPT)]


def test_a_kept_settings_name_stays_for_the_caller(tmp_path):
    """FR-IN-5 (8c review): the launcher keeps its held lock file out of the removal and removes it
    last itself; it is listed as left like any other entry, and the marker still goes."""
    root = _tree(tmp_path / "Sethlans", "sethlans.ini", ".launcher.lock", "manager/db.sqlite3", ".sethlans-data")
    result = remove_data(root, root, keep_settings_names=(".launcher.lock",))
    assert sorted(os.listdir(root)) == [".launcher.lock"]
    assert result.left == [(root, KEPT), (root / ".launcher.lock", FOREIGN)]
