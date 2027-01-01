# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.data_folder_presence``: after setup a data folder that is gone is never made anew (#928)."""
import shutil

import pytest

from shared import data_folder
from shared.data_folder_presence import DataFolderMissingError, require_present
from tests.unit._off_system_tmp import off_system_tmp_path_fixture
from tests.unit.shared._data_folder_helpers import own_dir
from tests.unit.shared._settings_env import clear_path_env, write_settings

FINISHED = "[setup]\nversion = 1\nmode = manager_worker\ncompleted_at = 2026-11-24T10:00:00+00:00\n"

tmp_path = off_system_tmp_path_fixture()


@pytest.fixture
def ini(tmp_path, monkeypatch):
    clear_path_env(monkeypatch)
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(tmp_path / "settings"))
    return tmp_path / "settings" / "sethlans.ini"


@pytest.fixture
def root(tmp_path, ini):
    """The configured data folder of a finished setup; not made yet."""
    folder = tmp_path / "data"
    write_settings(ini, f"{FINISHED}[paths]\ndata_dir = {folder}\n")
    return folder


def _missing(root):
    pass


def _empty(root):
    root.mkdir()


def _other_files(root):
    (root / "holiday").mkdir(parents=True)


def _empty_components(root):
    (root / "manager").mkdir(parents=True)


@pytest.mark.parametrize("make, said", [
    (_missing, "cannot be found"),
    (_empty, "holds no Sethlans data"),
    (_other_files, "holds no Sethlans data"),
    (_empty_components, "holds no Sethlans data"),
])
def test_a_data_folder_that_is_gone_is_refused_and_not_touched(root, ini, make, said):
    """#928: the manager's creation point and the worker's check both refuse it, name the folder and the
    settings file, and make nothing."""
    make(root)
    before = sorted(root.rglob("*")) if root.exists() else None

    for check in (lambda: data_folder.ensure_configured_data_root("manager"), lambda: require_present("worker")):
        with pytest.raises(DataFolderMissingError) as info:
            check()
        assert str(info.value).startswith(f"The data folder {root} {said}.")
        assert f"correct data_dir in {ini}" in str(info.value)

    assert (sorted(root.rglob("*")) if root.exists() else None) == before


@pytest.mark.parametrize("component", ["manager", "worker"])
def test_a_folder_from_before_the_marker_is_taken_over(root, component):
    """#928: an older install, or a copy without the marker, has its data under manager/ or worker/."""
    own_dir(root)  # an elevated account's plain mkdir belongs to Administrators, which is refused
    (own_dir(root / component) / "logs").mkdir()
    assert data_folder.ensure_configured_data_root("manager") == root
    assert (root / ".sethlans-data").is_file()


def test_the_first_start_after_setup_and_a_drive_that_comes_back(root, tmp_path):
    """#928: setup leaves only the marker and empty folders, which is enough; the same folder gone is refused,
    and works again once it is back."""
    data_folder.prepare_data_root(root)
    assert data_folder.ensure_configured_data_root("manager") == root
    away = shutil.move(root, tmp_path / "unplugged")
    with pytest.raises(DataFolderMissingError):
        data_folder.ensure_configured_data_root("manager")
    shutil.move(away, root)
    assert data_folder.ensure_configured_data_root("manager") == root


@pytest.mark.parametrize("env", ["SETHLANS_DATA_ROOT", "SETHLANS_WORKER_DATA_DIR"])
def test_an_overridden_data_folder_is_not_checked(root, tmp_path, monkeypatch, env):
    """#928: an operator's folder (Docker's empty /data) may be new."""
    monkeypatch.setenv(env, str(tmp_path / "new"))
    require_present("worker")


@pytest.mark.parametrize("text", [FINISHED, "[paths]\ndata_dir = {data}\n"], ids=["default-folder", "not-finished"])
def test_without_data_dir_or_a_finished_setup_nothing_is_checked(ini, tmp_path, text):
    """#928: the default folder, and a data_dir written by hand with no setup, are made as before."""
    write_settings(ini, text.format(data=tmp_path / "data"))
    require_present("worker")
