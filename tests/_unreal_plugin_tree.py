# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The plugin's ``sethlans_unreal`` package as the assembly lays it out, imported from a temporary folder.

Shared by the unit and integration fixtures of the Unreal plugin. Not a test module.
"""
import contextlib
import importlib
import shutil
import sys
from pathlib import Path

from shared import blender_addon_build
from shared.unreal_plugin_build.assemble import SHARED_MODULES

PLUGIN_PYTHON = Path(__file__).resolve().parents[1] / "unreal_plugin" / "SethlansUnreal" / "Content" / "Python"


class PluginPackage:
    """The imported package; ``core(name)`` is ``sethlans_unreal.core.<name>``."""

    def __init__(self, root):
        self.root = root

    def core(self, name):
        """The module ``sethlans_unreal.core.<name>``."""
        return importlib.import_module(f"sethlans_unreal.core.{name}")


def _forget_plugin_modules():
    for name in [n for n in sys.modules if n == "sethlans_unreal" or n.startswith("sethlans_unreal.")]:
        del sys.modules[name]


@contextlib.contextmanager
def plugin_package(tmp_path):
    """``Content/Python/`` and the shared modules copied into ``tmp_path`` (as the assembly does) and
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
