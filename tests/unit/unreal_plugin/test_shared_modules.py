# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The modules the plugin zip copies from the Blender add-on stay client-neutral (UP-PL-4, #475)."""
import ast
import re
import sys

import pytest

from shared import blender_addon_build
from shared.unreal_plugin_build.assemble import SHARED_MODULES

EDITOR_WORDS = re.compile(r"blender|bpy|unreal", re.IGNORECASE)
SIBLINGS = {name[:-3] for name in SHARED_MODULES}


def _source(name):
    return (blender_addon_build.addon_source_dir() / "core" / name).read_text(encoding="utf-8")


def test_the_set_is_the_seven_modules():
    """UP-PL-4, #475, chunk 5d1: errors.py and zip_names.py are copied with the five client modules."""
    assert set(SHARED_MODULES) == {"errors.py", "zip_names.py", "tls_client.py", "multipart.py", "client.py",
                                   "pairing.py", "store.py"}


@pytest.mark.parametrize("name", SHARED_MODULES)
def test_a_shared_module_names_no_editor(name):
    """UP-PL-4, #475: no editor name in code, comments or docstrings."""
    assert not EDITOR_WORDS.findall(_source(name))


@pytest.mark.parametrize("name", SHARED_MODULES)
def test_a_shared_module_imports_only_the_standard_library_and_its_siblings(name):
    """UP-PL-4, #475: the assembled set is complete (no import of an uncopied add-on module)."""
    for node in ast.walk(ast.parse(_source(name))):
        if isinstance(node, ast.Import):
            tops = {alias.name.split(".")[0] for alias in node.names}
            assert tops <= sys.stdlib_module_names, (name, tops)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            assert node.module.split(".")[0] in sys.stdlib_module_names, (name, node.module)
        elif isinstance(node, ast.ImportFrom) and node.module is None:
            # ``from . import tls_client``: each imported name is a sibling module.
            assert node.level == 1 and {alias.name for alias in node.names} <= SIBLINGS, (name, node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 1 and node.module in SIBLINGS, (name, node.level, node.module)


@pytest.mark.parametrize("name", SHARED_MODULES)
def test_a_shared_module_makes_no_dynamic_import(name):
    """UP-PL-4, #475: no ``__import__`` or ``importlib.import_module`` call hides an import from the check above."""
    for node in ast.walk(ast.parse(_source(name))):
        if isinstance(node, ast.Call):
            func = node.func
            called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            assert called not in ("__import__", "import_module"), (name, called)
