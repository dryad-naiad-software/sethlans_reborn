# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#446: the spec tests run in the normal unit suite, without an installer build."""
from __future__ import annotations

import re
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _need(path: Path) -> str:
    if not (ROOT / "deploy").is_dir():
        pytest.skip("deploy/ and requirements-dev.txt are not in the Docker test image")
    return path.read_text(encoding="utf-8")


def test_spec_tests_are_collected_without_pyinstaller(monkeypatch):
    """#446: the folder's conftest neither ignores nor skips its tests when PyInstaller cannot be imported."""
    monkeypatch.setitem(sys.modules, "PyInstaller", None)
    try:
        namespace = runpy.run_path(str(ROOT / "tests" / "unit" / "pyinstaller_specs" / "conftest.py"))
    except pytest.skip.Exception as skipped:
        pytest.fail(f"the conftest skips the whole folder: {skipped}")
    assert not {"collect_ignore", "collect_ignore_glob", "pytest_ignore_collect"} & set(namespace)


def test_dev_requirements_install_the_build_pyinstaller_on_windows():
    """#446: the dev install has PyInstaller, at the build's version, where the VERSIONINFO tests run."""
    dev = _need(ROOT / "requirements-dev.txt")
    build = _need(ROOT / "requirements-build.txt")
    version = re.search(r"^pyinstaller==(\S+)$", build, re.MULTILINE).group(1)
    assert f'pyinstaller=={version}; sys_platform == "win32"' in dev.splitlines()


def test_docker_test_image_has_the_build_requirements():
    """#446: the image that runs ``tests/unit`` copies the file the tray spec tests read."""
    dockerfile = _need(ROOT / "deploy" / "docker" / "manager" / "Dockerfile.test")
    assert "COPY requirements-build.txt /app/requirements-build.txt" in dockerfile.splitlines()
