# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Path rules: tile expansion shared by the file lists (BA-PF-4), and the
packing child's "inside the add-on's user folder" check (PF-E12).
"""
import os

import pytest

from blender_addon.sethlans.core import paths

from ._fakes import dir_link


@pytest.mark.parametrize('path, number, expanded', [
    ("//tex/skin.<UDIM>.png", 1001, "//tex/skin.1001.png"),
    ("//tex/skin.<UDIM>.png", 1012, "//tex/skin.1012.png"),
    ("//tex/skin.<UVTILE>.png", 1001, "//tex/skin.u1_v1.png"),
    ("//tex/skin.<UVTILE>.png", 1010, "//tex/skin.u10_v1.png"),
    ("//tex/skin.<UVTILE>.png", 1011, "//tex/skin.u1_v2.png"),
    ("//tex/skin.<UVTILE>.png", 1012, "//tex/skin.u2_v2.png"),
])
def test_tile_token_expands_per_tile(path, number, expanded):
    """BA-PF-4: <UDIM> becomes the tile number; <UVTILE> becomes u<(n-1001)%10+1>_v<(n-1001)//10+1>."""
    assert paths.expand_tile(path, number) == expanded


@pytest.fixture
def store_folder(tmp_path):
    folder = tmp_path / "user" / "sethlans"
    folder.mkdir(parents=True)
    (folder / "connection.json").write_bytes(b"{}")
    return str(folder)


@pytest.mark.parametrize('form, refused', [
    (lambda f: os.path.join(f, "connection.json"), True),
    (lambda f: os.path.join(f, "not", "made", "yet.png"), True),  # checked through its existing parents
    (lambda f: os.path.join(f, os.pardir, "sethlans", "connection.json"), True),
    (lambda f: f + "2", False),  # a sibling whose name starts the same
    (lambda f: os.path.join(os.path.dirname(f), "elsewhere.png"), False),
    (lambda f: "\\\\?\\C:\\anything\\connection.json", True),  # device namespace, refused outright
    (lambda f: "\\\\.\\GLOBALROOT\\Device\\HarddiskVolume1\\x", True),
    (lambda f: "//?/C:/anything/connection.json", True),
    (lambda f: "\\??\\C:\\anything\\connection.json", True),  # the NT object-manager form
    (lambda f: "/??/C:/anything/connection.json", True),
    (lambda f: "", False),
])
def test_names_folder_text_forms(store_folder, form, refused):
    """PF-E12: paths inside the user folder are refused in any spelling; others are not."""
    assert paths.names_folder(form(store_folder), store_folder) is refused


@pytest.mark.parametrize('path, refused', [
    ("\\\\nas\\share\\connection.json", True),  # cannot be compared by identity: refused
    ("//nas/share/connection.json", True),
    ("elsewhere.png", False),  # an ordinary path outside the folder stays allowed
])
def test_names_folder_fails_closed_without_inode_numbers(store_folder, tmp_path, monkeypatch, path, refused):
    """PF-E12: where the folder's file system reports no inode numbers (st_ino 0), every share path is refused."""
    monkeypatch.setattr(paths, '_identity', lambda _path: (7, 0))  # what os.stat gives on such a file system
    target = path if path.startswith(("\\", "/")) else str(tmp_path / path)
    assert paths.names_folder(target, store_folder) is refused


def test_names_folder_through_a_link(store_folder, tmp_path):
    """PF-E12 (security B1): a link to the user folder is refused by file identity."""
    link = tmp_path / "alias"
    dir_link(link, store_folder)
    assert paths.names_folder(str(link / "connection.json"), store_folder) is True


def test_names_folder_in_another_case(store_folder):
    """PF-E12 (security B1): an upper-case spelling is refused where the file system ignores case."""
    upper = store_folder.upper()
    if upper == store_folder or not os.path.isdir(upper) or not os.path.samefile(upper, store_folder):
        pytest.skip("this file system tells the upper-case folder apart")
    assert paths.names_folder(os.path.join(upper, "connection.json"), store_folder) is True


def test_names_folder_through_an_administrative_share(store_folder):
    """PF-E12 (security B1): the \\\\localhost\\<drive>$ form of the folder is refused by file identity."""
    drive, rest = os.path.splitdrive(store_folder)
    share = f"\\\\localhost\\{drive[:1]}${rest}"
    if not drive.endswith(":") or not os.path.isdir(share):
        pytest.skip("no administrative share of this drive is reachable here")
    assert paths.names_folder(share + "\\connection.json", store_folder) is True


@pytest.mark.parametrize('raw, library, problem', [
    ("//seq/f_0001.png", '', None),
    ("//lib\\..\\tex/x.png", '', None),
    ("//../tex/x.png", "//lib/props.blend", None),
    ("", '', None),
    ("/abs/x.png", '', paths.ABSOLUTE_TEXT),
    ("C:\\x\\y.png", '', paths.ABSOLUTE_TEXT),
    ("//tex/x.png", "C:/libs/props.blend", paths.ABSOLUTE_TEXT),
    ("//../shot/x.png", '', paths.LEAVES_TEXT),
    ("//../../x.png", "//lib/props.blend", paths.LEAVES_TEXT),
], ids=['relative', 'climb-back-inside', 'library-relative', 'unknown', 'posix-absolute', 'drive-absolute',
        'absolute-library', 'leaves-the-folder', 'leaves-through-the-library'])
def test_route_problem(raw, library, problem):
    """BA-ZIP-2: a stored path is followed in the zip only through // paths (its own and its library's) that never
    climb above the .blend's folder, since the zip unpacks under a folder of another name; '' is not known."""
    assert paths.route_problem(raw, library) == problem
