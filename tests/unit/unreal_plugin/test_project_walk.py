# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/project_walk.py``: what the project zip carries and what stops it (UP-ZIP-1, UP-ZIP-2, UP-PF-N3)."""
import os
import sys
import threading

import pytest

from tests.unit.blender_addon._fakes import dir_link

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="the file system cannot hold this name here")


def _touch(root, *parts, data=b"x"):
    path = root.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Shot"
    _touch(root, "Shot.uproject")
    return root


def _codes(walk):
    return {item.code: item for item in walk.findings}


def test_the_walk_lists_files_only_sorted_with_their_zip_names(plugin, project):
    """UP-ZIP-1: archive folder ``<ProjectFolderName>/``, files only, sorted by name, size and time as on disk."""
    _touch(project, "Content", "Maps", "Main.umap", data=b"12345")
    _touch(project, "Config", "DefaultEngine.ini")
    walk = plugin.core("project_walk").walk(str(project))
    assert [entry.arcname for entry in walk.entries] == [
        "Shot/Config/DefaultEngine.ini", "Shot/Content/Maps/Main.umap", "Shot/Shot.uproject"]
    main = walk.entries[1]
    assert (main.size, main.mtime_ns) == (5, os.stat(main.path).st_mtime_ns)
    assert main.path == str(project / "Content/Maps/Main.umap")
    assert walk.findings == ()


def test_skipped_folders_and_the_lists_for_the_notes(plugin, project):
    """UP-ZIP-1, UP-PF-N3: the skip list applies where it says; top-level dot names and deeper version control show."""
    for name in ("Saved", "Intermediate", "DerivedDataCache", ".git", ".svn", ".hg", ".vs", ".idea", ".vscode"):
        _touch(project, name, "f.bin")
    _touch(project, ".gitignore")
    _touch(project, ".cache", "keep.txt")
    _touch(project, "Content", "Saved", "keep.txt")  # only the top-level Saved is skipped
    _touch(project, "Plugins", "Fab", "Fab.uplugin")
    _touch(project, "Plugins", "Fab", "Intermediate", "o.obj")
    _touch(project, "Plugins", "Fab", "Saved", "s.log")
    _touch(project, "Plugins", "Fab", "Source", "Saved", "keep.txt")  # not the plugin's top
    _touch(project, "Plugins", "Fab", ".git", "config")
    _touch(project, "Plugins", "Plain", "Intermediate", "keep.txt")  # no .uplugin: not a plugin folder
    _touch(project, "Plugins", "SethlansUnreal", "SethlansUnreal.uplugin")
    _touch(project, "Plugins", "Mine", "sethlansunreal.uplugin")
    _touch(project, "Intermediate2", "keep.txt")
    walk = plugin.core("project_walk").walk(str(project))
    names = {entry.arcname for entry in walk.entries}
    assert {"Shot/Content/Saved/keep.txt", "Shot/Plugins/Fab/Source/Saved/keep.txt", "Shot/.gitignore", "Shot/.cache/keep.txt",
            "Shot/Plugins/Plain/Intermediate/keep.txt", "Shot/Plugins/Fab/.git/config", "Shot/Intermediate2/keep.txt",
            "Shot/Plugins/Fab/Fab.uplugin"} <= names
    assert not [name for name in names if "/Saved/s" in name or "Intermediate/o" in name or "SethlansUnreal" in name
                or "Mine" in name or name.startswith(("Shot/.git/", "Shot/.vs/", "Shot/DerivedDataCache"))]
    assert sorted(walk.skipped) == sorted([
        "Saved", "Intermediate", "DerivedDataCache", ".git", ".svn", ".hg", ".vs", ".idea", ".vscode",
        "Plugins/Fab/Intermediate", "Plugins/Fab/Saved", "Plugins/SethlansUnreal", "Plugins/Mine"])
    assert sorted(walk.dot_top) == [".cache", ".gitignore"]
    assert walk.vcs_deep == ("Plugins/Fab/.git",)


def test_a_skipped_folder_that_is_a_link_is_skipped_not_refused(plugin, project, tmp_path):
    """UP-ZIP-1 (v1.12): the skip names are tested before the link check, so an artist's ``Saved`` or ``Intermediate``
    on another drive is listed as skipped, never entered and no E1; the same inside a plugin folder."""
    outside = tmp_path / "outside"
    _touch(outside, "big.bin")
    _touch(project, "Plugins", "Fab", "Fab.uplugin")
    for rel in ("Saved", "DerivedDataCache", ".git", "Plugins/Fab/Intermediate"):
        dir_link(project / rel, outside)
    walk = plugin.core("project_walk").walk(str(project))
    assert walk.findings == ()
    assert sorted(walk.skipped) == [".git", "DerivedDataCache", "Plugins/Fab/Intermediate", "Saved"]
    assert not any("big.bin" in entry.arcname for entry in walk.entries)


def test_plugin_folders_are_under_plugins_mods_and_the_given_roots(plugin, project):
    """UP-ZIP-1 (v1.12): ``Intermediate`` and ``Saved`` of a plugin folder are skipped under ``Plugins/``, a top-level
    ``Mods/`` and each ``plugin_roots`` folder; elsewhere (and in a root not given) they are zipped."""
    for root in ("Plugins", "Mods", "Extra/Plugs", "Other"):
        _touch(project, root, "P", "P.uplugin")
        _touch(project, root, "P", "Intermediate", "o.obj")
        _touch(project, root, "P", "Source", "a.cpp")
    module = plugin.core("project_walk")

    def names(walk):
        return {entry.arcname for entry in walk.entries}

    given = module.walk(str(project), plugin_roots=("Extra/Plugs",))
    assert sorted(given.skipped) == ["Extra/Plugs/P/Intermediate", "Mods/P/Intermediate", "Plugins/P/Intermediate"]
    assert "Shot/Other/P/Intermediate/o.obj" in names(given)
    assert "Shot/Extra/Plugs/P/Source/a.cpp" in names(given)
    assert "Shot/Extra/Plugs/P/Intermediate/o.obj" in names(module.walk(str(project)))


def test_an_entry_carries_the_identity_of_the_walked_file(plugin, project):
    """UP-ZIP-3 (v1.12): ``st_dev`` and ``st_ino`` from the walk's ``lstat``, for the writer's check after the open."""
    entry = plugin.core("project_walk").walk(str(project)).entries[0]
    info = os.stat(entry.path)
    assert (entry.st_dev, entry.st_ino) == (info.st_dev, info.st_ino) and entry.st_ino


def _link_names(walk):
    return [item.split(":")[0] for item in _codes(walk)["UP-ZIP-E1"].items]


def test_links_and_special_files_are_refused_and_not_followed(plugin, project, tmp_path):
    """UP-ZIP-2 (E1): a file link, a folder link or junction, a link to the Sethlans plugin folder and a FIFO are
    listed; what a folder link points at is not walked."""
    outside = tmp_path / "outside"
    _touch(outside, "secret.txt")
    dir_link(project / "Linked", outside)
    (project / "Plugins").mkdir()
    dir_link(project / "Plugins" / "SethlansUnreal", outside)
    try:
        os.symlink(outside / "secret.txt", project / "file-link.txt")
    except OSError:
        pass
    if hasattr(os, "mkfifo"):
        os.mkfifo(project / "pipe")
    walk = plugin.core("project_walk").walk(str(project))
    expected = {"Linked", "Plugins/SethlansUnreal"}
    if (project / "file-link.txt").is_symlink():
        expected.add("file-link.txt")
    if hasattr(os, "mkfifo"):
        expected.add("pipe")
    assert set(_link_names(walk)) == expected
    assert _codes(walk)["UP-ZIP-E1"].text.startswith("The project folder has links or special files")
    assert [entry.arcname for entry in walk.entries] == ["Shot/Shot.uproject"]


def test_the_project_folder_itself_may_not_be_a_link(plugin, project, tmp_path):
    """UP-ZIP-2 (E1): a project folder that is a link or junction gives the finding and no files."""
    link = tmp_path / "ShotLink"
    dir_link(link, project)
    walk = plugin.core("project_walk").walk(str(link))
    assert walk.entries == () and _link_names(walk) == ["ShotLink"]


@pytest.mark.parametrize("name", [
    "A~1.txt", pytest.param("CON.txt", marks=POSIX_ONLY), pytest.param("trailing.", marks=POSIX_ONLY),
    pytest.param("a:b", marks=POSIX_ONLY)])
def test_a_name_that_breaks_a_rule_is_listed_with_its_reason(plugin, project, name):
    """UP-ZIP-2 (E2): the worker's component rules; the file is left out of the zip and named."""
    _touch(project, "Content", name)
    walk = plugin.core("project_walk").walk(str(project))
    item = _codes(walk)["UP-ZIP-E2"].items[0]
    assert item.startswith(f"Content/{name}: ") and len(item) > len(name) + 10
    assert all(not entry.arcname.endswith(name) for entry in walk.entries)


def test_a_backslash_in_a_name_is_e2(plugin, project):
    """UP-ZIP-2 (E2, v1.13): the zip would read a backslash as a separator; ``name_ok`` refuses it on any OS."""
    module = plugin.core("project_walk")
    walker = module._Walker(str(project), False, None, ())
    assert walker.name_ok(r"Content/a\b") is False and walker.name_ok("Content/ab") is True
    assert walker.names.items == [r"Content/a\b: a backslash in the name"]
    assert walker.name_ok("Content/" + "n" * 256) is False  # over 255 characters: no file system can hold it
    assert walker.name_ok("Content/" + "n" * 255) is True and len(walker.names.items) == 2


@POSIX_ONLY
def test_a_file_with_a_backslash_in_its_name_is_listed(plugin, project):
    """UP-ZIP-2 (E2, v1.13): on a file system that allows it, the walk lists the file and leaves it out."""
    _touch(project, "Content", "a" + chr(92) + "b.txt")
    walk = plugin.core("project_walk").walk(str(project))
    assert _codes(walk)["UP-ZIP-E2"].items == ("Content/a" + chr(92) + "b.txt: a backslash in the name",)
    assert all(chr(92) not in entry.arcname for entry in walk.entries)


def test_a_folder_that_breaks_a_rule_is_not_descended_into(plugin, project):
    """UP-ZIP-2 (E2): a refused folder is listed and its files are not."""
    _touch(project, "Content", "A~1", "inside.txt")
    walk = plugin.core("project_walk").walk(str(project))
    assert [item.split(":")[0] for item in _codes(walk)["UP-ZIP-E2"].items] == ["Content/A~1"]
    assert not any("inside" in entry.arcname for entry in walk.entries)


def test_clashes_use_the_folded_name_and_count_a_folder_part_of_a_name(plugin):
    """UP-ZIP-2 (E3): letter case, NFC against NFD, a file and a folder of one name; ``ß`` and ``SS`` differ."""
    walk_module = plugin.core("project_walk")

    def clash(*names):
        entries = [walk_module.Entry(f"/x/{n}", f"P/{n}", 1, 1) for n in names]
        return walk_module._clashes(entries).items

    assert len(clash("a.txt", "A.TXT")) == 1 and "a.txt" in clash("a.txt", "A.TXT")[0]
    assert len(clash("\u00e9", "e\u0301")) == 1
    assert clash("a", "A/b") == ["a: also a folder"] and clash("A", "a/b") == ["A: also a folder"]
    assert clash("\u00df", "SS") == [] and clash("a/b", "a/c") == [] and clash("a/b", "A2/b") == []


def test_a_real_case_duplicate_and_a_file_and_folder_clash_are_found(plugin, project, tmp_path):
    """UP-ZIP-2 (E3): on a file system that tells letter case apart, the walk itself finds them."""
    (tmp_path / "probe").write_bytes(b"x")
    if (tmp_path / "PROBE").exists():
        pytest.skip("this file system ignores letter case (Windows, macOS); the E3 logic test above covers it")
    _touch(project, "Content", "a.txt")
    _touch(project, "Content", "A.txt")
    _touch(project, "Content", "x")
    _touch(project, "Content", "X", "y.txt")
    items = _codes(plugin.core("project_walk").walk(str(project)))["UP-ZIP-E3"].items
    assert len(items) == 2 and any("a.txt" in item.lower() for item in items) and any("x" in item for item in items)


def test_too_many_files_and_too_large_a_project(plugin, project, monkeypatch):
    """UP-ZIP-2 (E4, E5): the entry limit stops the walk with its finding; the size limit gives E5 (limits lowered)."""
    module = plugin.core("project_walk")
    for n in range(5):
        _touch(project, "Content", f"f{n}.bin", data=b"12345678")
    monkeypatch.setattr(module, "MAX_ENTRIES", 3)
    walk = module.walk(str(project))
    assert len(walk.entries) == 3 and _codes(walk)["UP-ZIP-E4"].text.startswith("The project has more than 200,000 files")
    monkeypatch.setattr(module, "MAX_ENTRIES", 200_000)
    monkeypatch.setattr(module, "DEFAULT_MAX_UNCOMPRESSED", 20)
    walk = module.walk(str(project))
    assert _codes(walk)["UP-ZIP-E5"].text == "The project is larger than the farm takes by default (256 GiB)."


def test_files_that_cannot_be_opened_are_listed_with_the_os_error(plugin, project, monkeypatch):
    """UP-ZIP-2 (E6): a file that cannot be opened (locked) or a folder that cannot be listed gives its name and the
    OS error, with no local path; ``open_check=False`` opens nothing."""
    module = plugin.core("project_walk")
    _touch(project, "Content", "locked.uasset")
    real_open, real_scandir = os.open, os.scandir

    def fake_open(path, *args, **kwargs):
        if str(path).endswith("locked.uasset"):
            raise PermissionError(13, "The process cannot access the file")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", fake_open)
    walk = module.walk(str(project))
    assert _codes(walk)["UP-ZIP-E6"].items == ("Content/locked.uasset: The process cannot access the file",)
    assert "Shot/Content/locked.uasset" not in [entry.arcname for entry in walk.entries]
    unchecked = module.walk(str(project), open_check=False)
    assert "Shot/Content/locked.uasset" in [entry.arcname for entry in unchecked.entries]
    monkeypatch.undo()
    monkeypatch.setattr(os, "scandir", lambda path: (_ for _ in ()).throw(PermissionError(13, "Access is denied"))
                        if str(path).endswith("Content") else real_scandir(path))
    assert _codes(module.walk(str(project)))["UP-ZIP-E6"].items == ("Content: Access is denied",)


@pytest.mark.parametrize("folder", ["A~1", pytest.param("CON", marks=POSIX_ONLY)])
def test_the_project_folders_own_name_is_checked_and_the_walk_names_it(plugin, tmp_path, folder):
    """UP-ZIP-2 (E2, 5c gatekeeper): the folder name starts every name in the zip, so a name the worker's rules
    refuse (a short ``~1`` name; on POSIX a device name) is an error even when every file inside is fine; the walk
    also reports the name it zips under."""
    root = tmp_path / folder
    _touch(root, "Shot.uproject")
    walk = plugin.core("project_walk").walk(str(root))
    assert _codes(walk)["UP-ZIP-E2"].items[0].startswith(f"{folder}: ") and walk.folder_name == folder


def test_only_200_items_are_kept_and_the_rest_counted(plugin, project):
    """UP-ZIP-2: each finding lists up to 200 items; ``more`` counts the others."""
    for n in range(205):
        _touch(project, "Content", f"A~{n % 10}-{n}.txt")
    found = _codes(plugin.core("project_walk").walk(str(project)))["UP-ZIP-E2"]
    assert len(found.items) == 200 and found.more == 5


def test_cancel_is_checked_while_walking(plugin, project, monkeypatch):
    """UP-ZIP-2: the walk stops with ``Cancelled`` when the event is set (checked every 1,000 entries; lowered)."""
    module = plugin.core("project_walk")
    monkeypatch.setattr(module, "CANCEL_EVERY", 1)
    event = threading.Event()
    event.set()
    with pytest.raises(plugin.core("errors").Cancelled):
        module.walk(str(project), cancel=event)
