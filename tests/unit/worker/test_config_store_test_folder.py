# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pytest process reads the worker config from a scratch folder, not the real per-user one (#532)."""
import os
import platform
from pathlib import Path

from sethlans_worker_agent import config_store


def _real_per_user_folder() -> Path:
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Sethlans"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Sethlans"
    xdg = os.environ.get("XDG_DATA_HOME")
    return Path(xdg) / "sethlans" if xdg else Path.home() / ".local" / "share" / "sethlans"


def test_worker_identity_dir_is_not_under_the_real_per_user_folder():
    """#532: ``config.py`` loads ``config.json`` from here at import, so it must not be the real one."""
    identity = config_store.get_identity_dir().resolve()
    assert not identity.is_relative_to(_real_per_user_folder().resolve())
