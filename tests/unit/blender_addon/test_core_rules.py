# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender add-on core rules, read from the source (BA-AD-3, BA-AD-5).

The core must load without Blender and run on Blender 4.2's Python 3.11.
"""
import ast
import sys
from pathlib import Path

import blender_addon.sethlans.core as core

CORE_DIR = Path(core.__file__).parent
ADDON_DIR = CORE_DIR.parent
IMPORT_CALLS = frozenset({'import_module', '__import__'})


def _tree(path):
    return ast.parse(path.read_text(encoding='utf-8'), filename=str(path), feature_version=(3, 11))


def _imported_names(tree):
    """``(absolute top-level names, relative import count)`` of a module, dynamic imports included."""
    names, relative = [], 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                relative += 1
            else:
                names.append(node.module)
        elif isinstance(node, ast.Call):
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', None)
            if called in IMPORT_CALLS and node.args and isinstance(node.args[0], ast.Constant):
                names.append(str(node.args[0].value))
    return [name.split('.')[0] for name in names], relative


class TestCoreRules:
    def test_core_imports_no_bpy_and_only_the_standard_library(self):
        """BA-AD-5: no module under core/ imports bpy; BA-AD-3: absolute imports are standard library only."""
        files = sorted(CORE_DIR.glob('*.py'))
        assert len(files) >= 14
        found = {path.name: _imported_names(_tree(path))[0] for path in files}
        assert {name: mods for name, mods in found.items() if 'bpy' in mods} == {}
        outside = {name: [m for m in mods if m not in sys.stdlib_module_names] for name, mods in found.items()}
        assert {name: mods for name, mods in outside.items() if mods} == {}

    def test_every_addon_file_parses_as_python_3_11(self):
        """BA-AD-3: every add-on file parses with Blender 4.2's grammar (3.11)."""
        files = sorted(ADDON_DIR.rglob('*.py'))
        assert files
        for path in files:
            _tree(path)  # raises SyntaxError on newer syntax
