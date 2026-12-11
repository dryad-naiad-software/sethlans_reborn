# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/child_cleanup.py``: work folders, the 100-entry list of stale ``.part`` files, and their deletion by the
child: only on the share that answered, one share not tried again after its first ``OSError``, the temporary file
removed when a write fails (test 17: UP-SND-1, UP-SND-3)."""
import json
import os

import pytest


def test_old_work_folders_are_removed_and_the_rest_is_left(proc):
    """UP-SND-1: at editor start, folders older than an hour with a work folder's name; other names and new ones stay."""
    outbox = proc.store / "outbox"
    outbox.mkdir()
    old, new, odd = "a" * 32, "b" * 32, "keep-me"
    for name in (old, new, odd):
        (outbox / name).mkdir()
        os.utime(outbox / name, (1000, 1000))
    os.utime(outbox / new, (7000, 7000))
    assert proc.mod.clean_outbox(str(proc.store), now=1000 + 3601) == 1
    assert sorted(os.listdir(outbox)) == sorted([new, odd])


def test_the_work_folder_in_use_is_never_removed_even_when_old(proc):
    """UP-SND-1 (L5): ``clean_outbox`` leaves the registry's own work folder."""
    _popen, entry = proc.start()
    os.utime(entry.work, (1000, 1000))
    assert proc.mod.clean_outbox(str(proc.store), now=1000 + 7200) == 0 and os.path.isdir(entry.work)


def test_only_the_newest_hundred_stale_parts_are_kept(plugin, client_home, tmp_path):
    """UP-SND-3 (B1): ``stale-parts.json`` is local and holds at most 100 entries."""
    folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    folder.mkdir(parents=True, mode=0o700)
    cleanup = plugin.core("child_cleanup")
    for number in range(105):
        cleanup.add_stale(str(folder), str(tmp_path / "proj"), f"p{number}.part", "s", "u")
    notes = json.loads((folder / "stale-parts.json").read_text("utf-8"))
    assert len(notes) == 100 and notes[0]['partial_path'] == "p5.part"


@pytest.mark.parametrize("where, name", [("other", "Shot-1.zip.part"), ("up", "Shot-1.zip"), ("up/sub", "Shot-1.zip.part")])
def test_the_child_deletes_only_a_part_directly_in_the_saved_upload_folder(plugin, tmp_path, where, name):
    """UP-SND-3: outside the upload folder, or not a ``.part``, is never deleted."""
    share = tmp_path / "share"
    (share / "up").mkdir(parents=True)
    folder = share / where
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"keep")
    assert plugin.core("child_cleanup").remove_part(str(path), str(share), "up") is True
    assert path.exists()


def test_a_part_in_the_upload_folder_is_deleted_and_a_link_is_not_followed(plugin, tmp_path):
    """UP-SND-3 (5c security review): a regular ``.part`` goes; a link at that path is left (skipped without the right)."""
    share = tmp_path / "share"
    (share / "up").mkdir(parents=True)
    part = share / "up" / "a.zip.part"
    part.write_bytes(b"x")
    cleanup = plugin.core("child_cleanup")
    cleanup.remove_part(str(part), str(share), "up")
    assert not part.exists()
    target = tmp_path / "precious.txt"
    target.write_bytes(b"keep")
    try:
        os.symlink(target, part)
    except (OSError, NotImplementedError):
        pytest.skip("no right to make a symbolic link here")
    cleanup.remove_part(str(part), str(share), "up")
    assert target.exists() and os.path.islink(part)


def _stale_world(plugin, tmp_path, client_home, shares):
    folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    folder.mkdir(parents=True, mode=0o700)
    cleanup, parts = plugin.core("child_cleanup"), []
    for number, share in enumerate(shares):
        (tmp_path / share / "up").mkdir(parents=True, exist_ok=True)
        part = tmp_path / share / "up" / f"{number}.zip.part"
        part.write_bytes(b"x")
        cleanup.add_stale(str(folder), str(tmp_path / "proj"), str(part), str(tmp_path / share), "up")
        parts.append(part)
    return cleanup, folder, parts


def test_only_entries_of_the_probed_share_are_deleted(plugin, tmp_path, client_home):
    """UP-SND-3 (M2): entries on another share stay in the list."""
    cleanup, folder, parts = _stale_world(plugin, tmp_path, client_home, ["a", "b"])
    assert cleanup.delete_stale(str(folder), str(tmp_path / "proj"), str(tmp_path / "a")) == 1
    assert not parts[0].exists() and parts[1].exists()
    assert [note['share_folder'] for note in json.loads((folder / "stale-parts.json").read_text("utf-8"))] == [
        str(tmp_path / "b")]


def test_a_share_is_not_tried_again_after_its_first_oserror(plugin, tmp_path, client_home, monkeypatch):
    """UP-SND-3 (M2): after the first ``OSError`` on a share the rest of its entries stay and are not tried."""
    cleanup, folder, parts = _stale_world(plugin, tmp_path, client_home, ["a", "a", "a"])
    tried = []

    def refuse(path):
        tried.append(path)
        raise PermissionError(13, "no")

    monkeypatch.setattr(cleanup.os, "unlink", refuse)
    assert cleanup.delete_stale(str(folder), str(tmp_path / "proj"), str(tmp_path / "a")) == 0
    assert len(tried) == 1 and len(json.loads((folder / "stale-parts.json").read_text("utf-8"))) == 3


def test_a_failed_write_of_the_list_leaves_no_temporary_file(plugin, tmp_path, client_home, monkeypatch):
    """UP-SND-3 (L-c): the temporary file is removed when the write fails."""
    cleanup, folder, _parts = _stale_world(plugin, tmp_path, client_home, [])

    def refuse(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(cleanup.os, "replace", refuse)
    with pytest.raises(OSError):
        cleanup.add_stale(str(folder), str(tmp_path / "proj"), "p.part", "s", "u")
    assert os.listdir(folder) == []
