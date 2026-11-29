# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FR-IN-5 / AC-18: ``shared.data_removal.remove_data`` on real trees, with the real folder checks.

The data folder is made by the real ``shared.data_folder.prepare_data_root``
(owner-only, with its marker); links are junctions on Windows and symbolic
links elsewhere (``make_link``), so no privilege is needed. Every path is
under ``tmp_path`` (off ``/private/var`` on macOS, a refused system folder).
"""
import os

from shared import data_folder
from shared.data_removal import FOREIGN, remove_data
from tests.unit._off_system_tmp import off_system_tmp_path_fixture
from tests.unit.shared._data_folder_helpers import make_link, own_dir

tmp_path = off_system_tmp_path_fixture()


def _write(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_separate_data_folder_keeps_a_foreign_file_and_the_settings_folder_goes(tmp_path):
    """AC-18: the foreign file (and its folder) stays; manager/, worker/ and the settings folder go."""
    data = data_folder.prepare_data_root(tmp_path / "SethlansData")
    _write(data / "manager" / "db.sqlite3")
    _write(data / "worker" / "tools" / "blender.zip")
    foreign = _write(data / "holiday.jpg")
    settings = own_dir(tmp_path / "Sethlans")
    _write(settings / "sethlans.ini")
    _write(settings / "manager" / "tls" / "manager.key")
    _write(settings / "worker" / "config.json")
    result = remove_data(settings, data)
    assert sorted(os.listdir(data)) == ["holiday.jpg"]
    assert not settings.exists()
    assert (foreign, FOREIGN) in result.left


def test_links_inside_are_removed_without_touching_their_targets(tmp_path):
    """FR-IN-5: a link inside ``manager/`` and a linked ``worker/`` go as links; their targets stay."""
    outside = own_dir(tmp_path / "outside")
    precious = _write(outside / "precious.txt", "keep")
    root = data_folder.prepare_data_root(tmp_path / "Sethlans")
    _write(root / "sethlans.ini")
    make_link(root / "manager" / "media", outside)
    os.rmdir(root / "worker")
    make_link(root / "worker", outside)
    result = remove_data(root, root)
    assert result.left == []
    assert not root.exists()
    assert precious.read_text() == "keep"


def test_linked_settings_folder_is_refused_and_its_target_untouched(tmp_path):
    """FR-IN-5: a settings folder that is a link or junction is refused, not followed."""
    target = data_folder.prepare_data_root(tmp_path / "real")
    ini = _write(target / "sethlans.ini")
    link = make_link(tmp_path / "Sethlans", target)
    result = remove_data(link, link)
    assert ini.exists() and (target / ".sethlans-data").exists()
    assert result.removed == []
    assert result.left == [(link, "a link or junction, so nothing in it was removed")]
