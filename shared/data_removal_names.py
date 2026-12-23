# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The names ``shared.data_removal`` removes (FR-IN-5) and the signs a folder is Sethlans's, stdlib only.

Every name comes from the module that writes it: ``sethlans.ini`` and its
lock and ``setup/`` from ``shared.settings_file``, the launcher lock, the
tray markers and the launcher state from ``shared.launcher_names``, the
data marker and components from ``shared.data_folder``, the leftovers
from ``shared.setup_leftovers``. Only ``logs/`` is named here (the
launcher and setup mode each build ``<settings>/logs`` themselves).
"""
import os
import stat
from pathlib import Path
from typing import Tuple

from shared.data_folder import COMPONENTS, MARKER_NAME
from shared.data_folder_rules import is_link
from shared.launcher_names import (LAUNCHER_CHILDREN_NAME, LAUNCHER_LOCK_NAME, LAUNCHER_STATE_NAME, MARKER_LOGIN_START,
                                   MARKER_QUIT, MARKER_RESET, MARKER_RESTART, MARKER_RESTART_WORKER)
from shared.settings_file import SETTINGS_FILENAME, SETUP_SUBDIR, SETUP_TOKEN_NAME, lock_path
from shared.setup_leftovers import settings_leftover_names

LOGS_SUBDIR = "logs"

__all__ = ["COMPONENTS", "MARKER_NAME", "LOGS_SUBDIR", "has_settings_sign", "plain_file", "settings_names"]


def settings_names() -> Tuple[str, ...]:
    """The names removed from the settings folder, in removal order."""
    names = [SETTINGS_FILENAME, lock_path(Path(SETTINGS_FILENAME)).name, LAUNCHER_LOCK_NAME,
             SETUP_SUBDIR, LOGS_SUBDIR, *COMPONENTS, MARKER_RESTART, MARKER_RESTART_WORKER, MARKER_QUIT, MARKER_RESET,
             MARKER_LOGIN_START, *settings_leftover_names()]
    return tuple(dict.fromkeys(names))


def plain_file(path: Path) -> bool:
    """A regular file that is no link or reparse point (never followed)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and not is_link(path)


def _plain_dir(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not is_link(path)


def has_settings_sign(root: Path) -> bool:
    """True when ``root`` shows it is a Sethlans settings folder.

    ``sethlans.ini`` or the ``.sethlans-data`` marker as a plain file, or a
    plain ``setup/`` folder holding the setup token, the launcher state or
    the launcher's record of its children (#610).
    """
    if plain_file(root / SETTINGS_FILENAME) or plain_file(root / MARKER_NAME):
        return True
    setup = root / SETUP_SUBDIR
    names = (SETUP_TOKEN_NAME, LAUNCHER_STATE_NAME, LAUNCHER_CHILDREN_NAME)
    return _plain_dir(setup) and any(plain_file(setup / name) for name in names)
