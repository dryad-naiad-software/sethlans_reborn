# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The process environment of a packed (PyInstaller) manager that the packed launcher started (#831). No tests here."""
import os
import platform
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def packed_linux(monkeypatch, tmp_path):
    """Linux: both bundles' ``_internal`` are in the library path; the user's own folder comes after them."""
    bin_dir = tmp_path / 'bin'
    own, launcher = (str(bin_dir / name / '_internal') for name in ('manager', 'launcher'))
    user = str(tmp_path / 'my_internal_libs')  # the name alone does not make it a bundle's
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', own, raising=False)
    monkeypatch.setattr(sys, 'executable', str(bin_dir / 'manager' / 'run_manager'))
    monkeypatch.setattr(platform, 'system', lambda: 'Linux')
    monkeypatch.setenv('LD_LIBRARY_PATH', os.pathsep.join((own, launcher, user)))
    monkeypatch.setenv('LD_LIBRARY_PATH_ORIG', os.pathsep.join((launcher, user)))
    monkeypatch.setenv('_PYI_ARCHIVE_FILE', sys.executable)
    return SimpleNamespace(own=own, launcher=launcher, user=user)
