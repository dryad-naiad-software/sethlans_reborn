# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Shared paths + fixtures for the PyInstaller-spec regression tests.

The split across ``test_tray.py``, ``test_windows_resources.py``, and
``test_launcher_and_version_file.py`` keeps each module under the
project's 300-line file-size cap (the predecessor monolithic
``test_pyinstaller_specs.py`` was 580 lines). Constants and
fixture definitions live here so the three test modules don't drift. These
tests read files as text and do not need PyInstaller installed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BUILD_REQS = REPO_ROOT / "requirements-build.txt"
SPEC_DIR = REPO_ROOT / "packaging" / "pyinstaller"
TRAY_SPEC = SPEC_DIR / "tray_helper.spec"
LAUNCHER_SPEC = SPEC_DIR / "launcher.spec"
ICON_WIN = REPO_ROOT / "packaging" / "windows" / "sethlans.ico"

ALL_SPECS = {
    "launcher": SPEC_DIR / "launcher.spec",
    "manager": SPEC_DIR / "manager.spec",
    "worker": SPEC_DIR / "worker.spec",
    "tray_helper": TRAY_SPEC,
}


@pytest.fixture(scope="module")
def build_reqs_text() -> str:
    return BUILD_REQS.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def tray_spec_text() -> str:
    return TRAY_SPEC.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def launcher_spec_text() -> str:
    return LAUNCHER_SPEC.read_text(encoding="utf-8")
