# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared/outside_env.py``: outside programs get the environment as it was before our bundle changed it (#831)."""
import os
import platform
import sys

import pytest

from shared.outside_env import clean_this_process, outside_env
from tests.unit._packed_program import packed_linux  # noqa: F401 - fixture


def _paths(*entries):
    return os.pathsep.join(entries)


def test_the_original_value_is_restored_without_the_launchers_folder(packed_linux, monkeypatch):  # noqa: F811
    """#831: the user's value comes back although PyInstaller's copy of it holds the launcher's bundle; the
    bootloader's notes go; everything else, a secret for Caddy included, stays."""
    monkeypatch.setenv('SETHLANS_PROXY_SECRET_X', 'kept')
    before = dict(os.environ)

    env = outside_env()

    gone = {'LD_LIBRARY_PATH_ORIG', '_PYI_ARCHIVE_FILE'}
    assert env == {**{k: v for k, v in before.items() if k not in gone}, 'LD_LIBRARY_PATH': packed_linux.user}
    assert dict(os.environ) == before  # a copy


@pytest.mark.parametrize('user_set_one', [True, False])
def test_without_an_original_value_only_bundle_folders_go(packed_linux, user_set_one):  # noqa: F811
    """#831: no copy was kept, so the user's own entries stay; a variable that held nothing else is removed."""
    user = [packed_linux.user] if user_set_one else []
    env = outside_env({'LD_LIBRARY_PATH': _paths(packed_linux.own, *user)})
    assert env == ({'LD_LIBRARY_PATH': packed_linux.user} if user_set_one else {})


def test_macos_library_and_qt_paths(packed_linux, monkeypatch):  # noqa: F811
    """#831: on macOS the DYLD variables are cleaned; the tray's Qt paths into the bundle go too."""
    monkeypatch.setattr(platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(sys, 'executable', os.path.join(packed_linux.own, 'elsewhere', 'x'))  # no known .app layout
    own, user = packed_linux.own, packed_linux.user
    env = outside_env({
        'DYLD_LIBRARY_PATH': _paths(own, user), 'DYLD_FALLBACK_LIBRARY_PATH': own,
        'QT_PLUGIN_PATH': os.path.join(own, 'PySide6', 'Qt', 'plugins'), 'QML2_IMPORT_PATH': user})
    assert env == {'DYLD_LIBRARY_PATH': user, 'QML2_IMPORT_PATH': user}


@pytest.mark.parametrize('frozen, system', [(False, 'Linux'), (True, 'Windows')])
def test_nothing_changes_from_source_and_on_windows(packed_linux, monkeypatch, frozen, system):  # noqa: F811
    """#831: only a packed program on Linux or macOS has something to undo."""
    monkeypatch.setattr(sys, 'frozen', frozen)
    monkeypatch.setattr(platform, 'system', lambda: system)
    assert outside_env() == dict(os.environ)


def test_the_process_itself_is_cleaned_for_the_browser(packed_linux):  # noqa: F811
    """#831: ``webbrowser`` takes no environment, so the process's own is changed in place."""
    expected = outside_env()
    clean_this_process()
    assert dict(os.environ) == expected
    assert os.environ['LD_LIBRARY_PATH'] == packed_linux.user
