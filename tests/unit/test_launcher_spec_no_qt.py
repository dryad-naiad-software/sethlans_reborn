# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The launcher, manager and worker bundles carry no tray and no Qt (AC-21, OQ-10),
and the macOS launcher app is menu-bar only (owner decision, chunk 7 Q2).

The specs are parsed with ``ast`` (a name in a comment does not count) and need no
PyInstaller, so these run in every test environment. Whether PyInstaller's real
analysis then leaves Qt out is checked by the build, not here.
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

SPEC_DIR = Path(__file__).resolve().parents[2] / "packaging" / "pyinstaller"
QT_FREE_SPECS = ("launcher", "manager", "worker")


def _load_tray_filter():
    spec = importlib.util.spec_from_file_location("tray_filter", SPEC_DIR / "tray_filter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tray_filter = _load_tray_filter()


def _calls(tree: ast.AST, name: str) -> list[ast.Call]:
    return [node for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name]


def _keyword(call: ast.Call, name: str) -> ast.expr:
    return next(kw.value for kw in call.keywords if kw.arg == name)


def _excluded(node: ast.expr) -> list:
    """The names an ``excludes=`` value lists: string literals and ``QT_EXCLUDES``."""
    if isinstance(node, ast.Name) and node.id == "QT_EXCLUDES":
        return list(tray_filter.QT_EXCLUDES)
    assert isinstance(node, ast.List), ast.unparse(node)
    names = []
    for elt in node.elts:
        names += _excluded(elt.value) if isinstance(elt, ast.Starred) else [ast.literal_eval(elt)]
    return names


@pytest.mark.parametrize(("name", "kept"), [
    ("shared.tray", False),
    ("shared.tray.app", False),
    ("shared.run_tray", False),
    ("shared.tray_lookalike", True),
    ("shared.settings_file", True),
])
def test_not_tray_drops_only_the_tray_modules(name, kept):
    """AC-21: the collect_submodules filter drops the tray package, its submodules and
    run_tray, and nothing that only starts with the same letters."""
    assert tray_filter.not_tray(name) is kept


@pytest.mark.parametrize("component", QT_FREE_SPECS)
def test_spec_filters_the_tray_and_excludes_qt(component):
    """AC-21: ``shared`` is collected with the tray filter, and Analysis excludes PySide6,
    shiboken6 and the tray modules, so no import can pull Qt back in."""
    tree = ast.parse((SPEC_DIR / f"{component}.spec").read_text(encoding="utf-8"))
    imports = {(node.module, alias.name) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
               for alias in node.names}
    assert {("tray_filter", "not_tray"), ("tray_filter", "QT_EXCLUDES")} <= imports
    shared = [call for call in _calls(tree, "collect_submodules")
              if isinstance(call.args[0], ast.Constant) and call.args[0].value == "shared"]
    assert len(shared) == 1 and ast.unparse(_keyword(shared[0], "filter")) == "not_tray"
    (analysis,) = _calls(tree, "Analysis")
    excludes = set(_excluded(_keyword(analysis, "excludes")))
    assert {"PySide6", "shiboken6", "shared.tray", "shared.run_tray"} <= excludes


def test_macos_launcher_app_is_menu_bar_only():
    """Chunk 7 Q2 (owner decision): ``LSUIElement`` True, so the launcher app shows no Dock
    tile, like the tray."""
    tree = ast.parse((SPEC_DIR / "launcher.spec").read_text(encoding="utf-8"))
    (bundle,) = _calls(tree, "BUNDLE")
    plist = _keyword(bundle, "info_plist")
    values = {ast.literal_eval(key): value for key, value in zip(plist.keys, plist.values)}
    assert isinstance(values["LSUIElement"], ast.Constant) and values["LSUIElement"].value is True
