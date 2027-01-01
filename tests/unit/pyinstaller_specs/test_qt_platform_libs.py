# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux tray brings the display libraries Qt needs, or is not built (issue #910)."""
from __future__ import annotations

import importlib.util
import re

import pytest

from .conftest import REPO_ROOT, SPEC_DIR, TRAY_SPEC

PLUGIN = ("PySide6/Qt/plugins/platforms/libqxcb.so", "/site/libqxcb.so", "BINARY")
OTHER = ("PySide6/Qt/plugins/imageformats/libqgif.so", "/site/libqgif.so", "BINARY")
CURSOR = ("libxcb-cursor.so.0", "/usr/lib/libxcb-cursor.so.0", "BINARY")
IMPORTS = {"/site/libqxcb.so": [("libxcb-cursor.so.0", None), ("libxcb.so.1", None), ("libz.so.1", "/lib/libz.so.1")],
           "/site/libqgif.so": [("libother.so.1", None)]}


@pytest.fixture(scope="module")
def module():
    spec = importlib.util.spec_from_file_location("_qt_platform_libs_under_test", SPEC_DIR / "qt_platform_libs.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def check(module, *binaries):
    """With PyInstaller's answers: it leaves libxcb.so.1 to the user's system."""
    module.check_platform_libraries(binaries, IMPORTS.get, lambda name: name != "libxcb.so.1")


def test_a_missing_display_library_stops_the_build_with_its_package(module):
    """#910: only what a platform plug-in needs and PyInstaller would have bundled."""
    with pytest.raises(SystemExit) as stopped:
        check(module, PLUGIN, OTHER)
    text = str(stopped.value)
    assert "not installed here: libxcb-cursor.so.0.\n" in text and "apt-get install libxcb-cursor0\n" in text


def test_a_complete_bundle_is_built(module):
    """#910: a library that came into the bundle some other way is not missing."""
    check(module, PLUGIN, OTHER, CURSOR)


def test_a_bundle_without_the_x11_plug_in_stops_the_build(module):
    """#910: a changed folder layout must not turn the check off silently."""
    with pytest.raises(SystemExit, match="libqxcb.so is not in the tray bundle"):
        check(module, OTHER)


def test_the_tray_spec_checks_what_it_ships_on_linux():
    """#910: after the analysis, before the files are collected."""
    text = TRAY_SPEC.read_text(encoding="utf-8")
    call = "    check_platform_libraries(a.binaries, get_imports, include_library)\n"
    order = [text.index(part) for part in ("a = Analysis(", "if sys.platform == 'linux':\n", call, "PYZ(a.pure)")]
    assert order == sorted(order)


@pytest.mark.parametrize("path", [".github/workflows/build-installers.yml", "tools/build_linux_installer.sh"])
def test_the_packages_are_installed_or_named_before_the_build(module, path):
    """#910: the CI job installs, and the script for a build by hand names, every package the check asks for."""
    if not (REPO_ROOT / path).is_file():
        pytest.skip(f"{path} is not in the Docker test image")
    text = (REPO_ROOT / path).read_text(encoding="utf-8")
    assert set(module.PACKAGES.values()) <= set(re.findall(r"lib[a-z0-9-]+", text))
