# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-user folder, token store and settings (UP-NET-2, UP-NET-3, UP-NET-5, UP-UI-7, test 15)."""
import json
import os

import pytest

from tests.unit.blender_addon._fakes import dir_link

HOME_POSIX = "/home/ann"
INSIDE_TEXT = "The Sethlans folder is inside this project; the token would travel with the project."
MANAGER_ROOT = r"\\nas\sethlans"


@pytest.fixture
def folder(client_home, plugin):
    path = client_home / "data" / "unreal-plugin"
    plugin.core("paths").ensure_folder(str(path))
    return str(path)


def _connection(plugin):
    return plugin.core("store").Connection("https://192.0.2.10:8080", "ab" * 32, "sbt_" + "t" * 43, 7, "ann", "Pc")


@pytest.mark.parametrize(("system", "environ", "home", "expected"), [
    ("win32", {"LOCALAPPDATA": r"C:\Users\ann\AppData\Local"}, None, r"C:\Users\ann\AppData\Local\Sethlans\unreal-plugin"),
    ("win32", {"LOCALAPPDATA": r"\\nas\home\ann"}, None, r"\\nas\home\ann\Sethlans\unreal-plugin"),
    ("darwin", {}, "/Users/ann", "/Users/ann/Library/Application Support/Sethlans/unreal-plugin"),
    ("linux", {"XDG_DATA_HOME": "/data/xdg"}, HOME_POSIX, "/data/xdg/sethlans/unreal-plugin"),
    ("linux", {"XDG_DATA_HOME": "relative/xdg"}, HOME_POSIX, "/home/ann/.local/share/sethlans/unreal-plugin"),
    ("linux", {"XDG_DATA_HOME": ""}, HOME_POSIX, "/home/ann/.local/share/sethlans/unreal-plugin"),
    ("linux", {}, HOME_POSIX, "/home/ann/.local/share/sethlans/unreal-plugin"),
])
def test_user_folder_by_operating_system(plugin, system, environ, home, expected):
    """UP-NET-2: the three per-OS shapes, and ``XDG_DATA_HOME`` only when absolute."""
    assert plugin.core("paths").user_folder(environ, system, home) == expected


@pytest.mark.parametrize("environ", [{}, {"LOCALAPPDATA": ""}, {"LOCALAPPDATA": r"AppData\Local"},
                                     {"LOCALAPPDATA": r"\Users\ann"}, {"LOCALAPPDATA": "C:Users"}])
def test_a_missing_or_relative_localappdata_is_refused_not_replaced(plugin, environ):
    """UP-NET-2: no fallback on Windows."""
    paths = plugin.core("paths")
    with pytest.raises(plugin.core("errors").StoreRefused) as caught:
        paths.user_folder(environ, "win32", "C:/Users/ann")
    assert caught.value.text == ("Windows gave no per-user data folder (LOCALAPPDATA), "
                                 "so Sethlans cannot keep its connection.")


def test_a_missing_home_is_refused(plugin):
    """UP-NET-2 (choice): no usable home on macOS or Linux is a refusal, not a relative folder."""
    with pytest.raises(plugin.core("errors").StoreRefused):
        plugin.core("paths").user_folder({}, "linux", "")


def test_ensure_folder_makes_the_folder_and_the_outbox_is_inside(plugin, client_home):
    """UP-NET-2: the folder is made (twice is fine); the outbox sits in it."""
    paths = plugin.core("paths")
    target = str(client_home / "a" / "b")
    paths.ensure_folder(target)
    paths.ensure_folder(target)
    assert os.path.isdir(target)
    assert paths.outbox(target) == os.path.join(target, "outbox")


def test_the_store_round_trips_in_the_folder(plugin, folder, tmp_path):
    """UP-NET-3: save, load, forget the token, delete."""
    settings, project = plugin.core("settings"), str(tmp_path / "proj")
    stored = _connection(plugin)
    settings.save_connection(folder, "", stored)
    assert settings.load_connection(folder, project) == stored
    settings.forget_token(folder, project)
    assert not settings.load_connection(folder, project).has_token
    settings.delete_connection(folder, project)
    assert settings.load_connection(folder, project) is None


def test_a_folder_inside_the_project_is_refused_before_reading_and_before_writing(plugin, client_home):
    """UP-NET-3: every call refuses with the project text, and nothing is read, written or deleted."""
    settings, store = plugin.core("settings"), plugin.core("store")
    project = client_home / "proj"
    inside = project / "Saved" / "Sethlans"
    plugin.core("paths").ensure_folder(str(inside))
    settings.save_connection(str(inside), "", _connection(plugin))   # a file already there (no project given)
    before = sorted(os.listdir(inside))
    calls = [lambda: settings.load_connection(str(inside), str(project)),
             lambda: settings.save_connection(str(inside), str(project), _connection(plugin)),
             lambda: settings.forget_token(str(inside), str(project)),
             lambda: settings.delete_connection(str(inside), str(project)),
             lambda: settings.load_settings(str(inside), str(project)),
             lambda: settings.save_settings(str(inside), str(project), settings.Settings("", "up"))]
    for call in calls:
        with pytest.raises(plugin.core("errors").StoreRefused) as caught:
            call()
        assert caught.value.text == INSIDE_TEXT
    assert sorted(os.listdir(inside)) == before
    assert store.load(str(inside)) == _connection(plugin)


def test_a_project_folder_with_a_similar_name_does_not_count_as_inside(plugin, folder):
    """UP-NET-3: compared by path parts, not by text prefix."""
    sibling = folder + "-project"
    plugin.core("paths").check_folder(folder, sibling)


def test_a_folder_outside_the_profile_is_refused_by_the_store_rules(plugin, tmp_path, client_home):
    """UP-NET-3: the shared rules still run."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    with pytest.raises(plugin.core("errors").StoreRefused):
        plugin.core("paths").check_folder(str(elsewhere), "")


def test_settings_default_without_a_file(plugin, folder):
    """UP-NET-5: no file gives an empty share folder and ``sethlans-uploads``."""
    settings = plugin.core("settings")
    assert settings.load_settings(folder, "") == settings.Settings("", "sethlans-uploads")


def test_settings_round_trip(plugin, folder, tmp_path):
    """UP-NET-5, UP-UI-7: what is saved is what is loaded; the file is JSON of the three keys."""
    settings = plugin.core("settings")
    share = str(tmp_path / "share")
    settings.save_settings(folder, "", settings.Settings(share, "up\\zips"))
    loaded = settings.load_settings(folder, "")
    assert loaded == settings.Settings(share, "up/zips")
    with open(os.path.join(folder, "settings.json"), encoding="utf-8") as handle:
        assert set(json.load(handle)) == {"version", "share_folder", "upload_folder"}
    assert [n for n in os.listdir(folder) if n.endswith(".tmp")] == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_settings_file_is_private_on_posix(plugin, folder):
    """UP-NET-5: mode 0o600."""
    settings = plugin.core("settings")
    settings.save_settings(folder, "", settings.Settings("", "up"))
    assert os.stat(os.path.join(folder, "settings.json")).st_mode & 0o777 == 0o600


@pytest.mark.parametrize("content", [
    b"not json", b"[]", b'{"version": 2, "share_folder": "", "upload_folder": "up"}',
    b'{"version": true, "share_folder": "", "upload_folder": "up"}',
    b'{"version": 1, "share_folder": "", "upload_folder": "up", "extra": 1}',
    b'{"version": 1, "share_folder": "relative", "upload_folder": "up"}',
    b'{"version": 1, "share_folder": 5, "upload_folder": "up"}',
    b'{"version": 1, "share_folder": "", "upload_folder": "../x"}',
    b'{"version": 1, "share_folder": "", "upload_folder": ""}',
    b'{"version": 1, "share_folder": "", "upload_folder": "up"}' + b" " * (64 * 1024),
    b"\xff\xfe",
], ids=["text", "array", "version-2", "version-true", "extra-key", "relative-share", "share-not-text", "upload-dotdot",
        "upload-empty", "over-64-KiB", "not-utf8"])
def test_a_malformed_settings_file_gives_the_defaults_and_stays(plugin, folder, content):
    """UP-NET-5: defaults for a malformed file; the file is left in place."""
    settings = plugin.core("settings")
    path = os.path.join(folder, "settings.json")
    with open(path, "wb") as handle:
        handle.write(content)
    assert settings.load_settings(folder, "") == settings.Settings()
    with open(path, "rb") as handle:
        assert handle.read() == content


@pytest.mark.parametrize("bad", [("relative", "up"), ("", "../up"), ("", ""), ("", "a:b"), ("x" * 1025, "up"), (5, "up"),
                                 ("", 5)])
def test_saving_a_value_that_breaks_a_rule_raises_and_writes_nothing(plugin, folder, tmp_path, bad):
    """UP-NET-5, UP-UI-7: ``ValueError``; no file."""
    settings = plugin.core("settings")
    share, upload = bad
    if share == "x" * 1025:
        share = str(tmp_path) + share
    with pytest.raises(ValueError):
        settings.save_settings(folder, "", settings.Settings(share, upload))
    assert os.listdir(folder) == []


def test_an_unsaved_share_folder_is_e10_while_settings_shows_the_pre_filled_unc(plugin, folder):
    """UP-UI-7, UP-PF-E10: on Windows the field shows the manager's root, saves nothing; Check gives E10."""
    settings = plugin.core("settings")
    loaded = settings.load_settings(folder, "")
    assert settings.share_folder_shown(loaded, MANAGER_ROOT, "win32") == MANAGER_ROOT
    assert settings.load_settings(folder, "") == loaded and not os.path.exists(os.path.join(folder, "settings.json"))
    assert loaded.share_folder == ""


@pytest.mark.parametrize(("system", "root", "saved", "expected"), [
    ("win32", MANAGER_ROOT, "", MANAGER_ROOT),
    ("win32", MANAGER_ROOT, "D:\\mine", "D:\\mine"),
    ("win32", "", "", ""),
    ("win32", r"C:\not\unc", "", ""),
    ("win32", r"\\nas\C$", "", ""),
    ("linux", MANAGER_ROOT, "", ""),
    ("darwin", MANAGER_ROOT, "", ""),
    ("linux", MANAGER_ROOT, "/mnt/share", "/mnt/share"),
])
def test_share_folder_shown(plugin, system, root, saved, expected):
    """UP-UI-7: the saved folder; else the pre-fill on Windows only, only when it passes the UNC rules."""
    settings = plugin.core("settings")
    assert settings.share_folder_shown(settings.Settings(saved), root, system) == expected


def test_a_project_folder_reached_by_another_name_is_found_by_identity(plugin, client_home):
    """UP-NET-3: the project folder given as a link to the real one still holds the folder (``os.path.samestat``)."""
    real = client_home / "proj"
    inside = real / "Saved" / "Sethlans"
    plugin.core("paths").ensure_folder(str(inside))
    alias = client_home / "alias"
    dir_link(alias, real)
    with pytest.raises(plugin.core("errors").StoreRefused) as caught:
        plugin.core("paths").check_folder(str(inside), str(alias))
    assert caught.value.text == INSIDE_TEXT


def test_a_settings_file_that_is_a_link_is_not_read(plugin, folder, tmp_path):
    """UP-NET-5: a link at ``settings.json`` gives the defaults, on Windows too."""
    settings = plugin.core("settings")
    target = tmp_path / "real.json"
    target.write_text('{"version": 1, "share_folder": "", "upload_folder": "other"}')
    path = os.path.join(folder, "settings.json")
    try:
        os.symlink(target, path)
    except OSError as exc:
        pytest.skip(f"no symlink right here: {exc}")
    assert settings.load_settings(folder, "") == settings.Settings()


@pytest.mark.parametrize("share", ["\u0000", "C:\\a\nb", "/a\tb"], ids=["nul", "newline", "tab"])
def test_a_share_folder_with_a_control_character_is_refused(plugin, folder, share):
    """UP-NET-5: control characters and NUL."""
    settings = plugin.core("settings")
    with pytest.raises(ValueError):
        settings.save_settings(folder, "", settings.Settings(share, "up"))


@pytest.mark.skipif(os.name != "nt", reason="Windows folder shapes")
@pytest.mark.parametrize("share", [r"\rooted", "C:drive-relative"])
def test_on_windows_a_share_folder_needs_a_drive_or_unc_root(plugin, folder, share):
    """UP-NET-5: a root without a drive is refused."""
    settings = plugin.core("settings")
    with pytest.raises(ValueError):
        settings.save_settings(folder, "", settings.Settings(share, "up"))


def test_a_settings_path_that_is_not_a_regular_file_gives_the_defaults(plugin, folder):
    """UP-NET-5: a folder (or on POSIX a FIFO) in place of ``settings.json`` is not read, and nothing blocks."""
    settings = plugin.core("settings")
    os.mkdir(os.path.join(folder, "settings.json"))
    assert settings.load_settings(folder, "") == settings.Settings()
