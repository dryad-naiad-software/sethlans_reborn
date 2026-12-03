# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The e2e teardown deletes temp folders that hold read-only files and folders (#435)."""

import os
import stat
import sys

import pytest

from tests.e2e.tree_cleanup import remove_tree

READ_ONLY_FILE = stat.S_IREAD
READ_ONLY_DIR = stat.S_IREAD | stat.S_IEXEC


def test_remove_tree_deletes_read_only_files_and_folders(tmp_path):
    """#435: the worker's read-only scene cache (SC-WK-3) no longer leaves the class temp folder behind.

    Read-only files inside read-only folders, as the scene cache holds them,
    are removed on this OS, and the call is strict (it would raise if
    anything were left).
    """
    root = tmp_path / "e2e_core"
    tree = root / "worker_data" / "scenes" / "p" / "0123456789abcdef" / "tree"
    (tree / "textures").mkdir(parents=True)
    for path in (tree / "scene.blend", tree / "textures" / "red.png"):
        path.write_bytes(b"x")
        os.chmod(path, READ_ONLY_FILE)
    for folder in (tree / "textures", tree):
        os.chmod(folder, READ_ONLY_DIR)
    assert not os.stat(tree / "scene.blend").st_mode & stat.S_IWUSR

    remove_tree(root, strict=True)

    assert not root.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_remove_tree_leaves_files_behind_a_junction_untouched(tmp_path):
    """#435: a junction inside the tree is removed as a link; the read-only file it points at keeps its attribute."""
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    kept = outside / "config.json"
    kept.write_text("token", encoding="utf-8")
    os.chmod(kept, READ_ONLY_FILE)
    root = tmp_path / "e2e_core"
    (root / "worker_data").mkdir(parents=True)
    _winapi.CreateJunction(str(outside), str(root / "worker_data" / "link"))

    remove_tree(root, strict=True)

    assert not root.exists()
    assert kept.read_text(encoding="utf-8") == "token"
    assert not os.stat(kept).st_mode & stat.S_IWUSR, "the file outside the tree lost its read-only attribute"
