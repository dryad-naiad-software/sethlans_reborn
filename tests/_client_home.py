# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``client_home`` fixture of the editor clients' tests, imported by the conftests that use it. Not a test module."""
import os

import pytest


@pytest.fixture
def client_home(tmp_path, monkeypatch):
    """A scratch profile for the editor clients' stores: ``HOME`` and ``USERPROFILE`` point at ``tmp_path/home``, and
    ``APPDATA`` and ``LOCALAPPDATA`` at folders inside it, all mode 0o700, so the store's folder check never sees
    the real profile (a child process inherits it)."""
    home = tmp_path / "home"
    roaming, local = home / "AppData" / "Roaming", home / "AppData" / "Local"
    for path in (roaming, local):
        path.mkdir(parents=True)
    for path in (home, home / "AppData", roaming, local):
        os.chmod(path, 0o700)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    return home
