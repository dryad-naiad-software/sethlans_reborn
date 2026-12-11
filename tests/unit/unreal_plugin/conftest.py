# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
import importlib
import shutil
import sys
from pathlib import Path

import pytest

from shared import blender_addon_build
from shared.unreal_plugin_build.assemble import SHARED_MODULES
from tests.unit.unreal_plugin._plugin_zip_fakes import install
from tests.unit.unreal_plugin._preflight_world import World

PLUGIN_PYTHON = Path(__file__).resolve().parents[3] / "unreal_plugin" / "SethlansUnreal" / "Content" / "Python"


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A plugin source copy, pins and a cache folder under ``tmp_path``, nothing fetched yet."""
    return install(monkeypatch, tmp_path)


class PluginPackage:
    """The plugin's ``sethlans_unreal`` package as the assembly lays it out, imported from a temporary folder."""

    def __init__(self, root):
        self.root = root

    def core(self, name):
        """The module ``sethlans_unreal.core.<name>``."""
        return importlib.import_module(f"sethlans_unreal.core.{name}")


def _forget_plugin_modules():
    for name in [n for n in sys.modules if n == "sethlans_unreal" or n.startswith("sethlans_unreal.")]:
        del sys.modules[name]


@pytest.fixture
def plugin(tmp_path):
    """``Content/Python/`` and the six shared modules copied into ``tmp_path`` (as the assembly does) and
    ``sethlans_unreal`` imported from there; removed from ``sys.modules`` and ``sys.path`` afterwards."""
    root = tmp_path / "plugin_python"
    shutil.copytree(PLUGIN_PYTHON, root, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    core = root / "sethlans_unreal" / "core"
    for name in SHARED_MODULES:
        shutil.copyfile(blender_addon_build.addon_source_dir() / "core" / name, core / name)
    _forget_plugin_modules()
    sys.path.insert(0, str(root))
    importlib.invalidate_caches()
    try:
        yield PluginPackage(root)
    finally:
        sys.path.remove(str(root))
        _forget_plugin_modules()


@pytest.fixture
def farm(plugin, tmp_path):
    """One clean pre-flight world (editor facts, plan, connection, settings) to change one field of."""
    return World(plugin, tmp_path)
