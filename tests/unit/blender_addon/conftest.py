# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Fixtures for the Blender add-on core's unit tests.

The core is imported as ``blender_addon.sethlans.core.<module>`` through
``pytest.ini``'s ``pythonpath = .`` (namespace packages from the repo root);
no import set-up is needed here.

- ``client_home`` (``tests/unit/conftest.py``): the home folder (and on Windows ``%APPDATA%`` and
  ``%LOCALAPPDATA%`` inside it) points at ``tmp_path``, so the store's
  folder check (BA-NET-6) runs against a scratch profile, never the real one.
- ``user_folder``: the add-on's user folder inside that profile, mode 0o700.
- ``tasks``: a list a test appends its ``Task`` objects to; each is cancelled
  and joined at teardown, so no thread outlives its test.
"""
import pytest

from ._fakes import private_folder


@pytest.fixture
def user_folder(client_home):
    return private_folder(client_home / "extensions" / ".user" / "user_default" / "sethlans")


@pytest.fixture
def tasks():
    started = []
    yield started
    for task in started:
        task.cancel()
        task.thread.join(5)
