# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The plugin's Python files follow the plugin's rules (UP-PL-2, test 12)."""
import ast
import sys

import pytest

from tests.unit.unreal_plugin.conftest import PLUGIN_PYTHON

FILES = sorted(PLUGIN_PYTHON.rglob("*.py"))
UNREAL_ALLOWED = {"init_unreal.py"}


def _may_import_unreal(path):
    return path.name in UNREAL_ALLOWED or "glue" in path.relative_to(PLUGIN_PYTHON).parts


def _tops(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            yield node.module.split(".")[0]


def _id(path):
    return str(path.relative_to(PLUGIN_PYTHON)).replace("\\", "/")


def test_there_are_plugin_files_to_check():
    """UP-PL-2: the parametrized checks below are not empty."""
    assert any(path.parent.name == "core" for path in FILES)


@pytest.mark.parametrize("path", FILES, ids=_id)
def test_a_plugin_file_parses_as_python_3_11_and_follows_the_file_rules(path):
    """UP-PL-2: parses as 3.11; SPDX header; at most 300 lines."""
    text = path.read_text(encoding="utf-8")
    ast.parse(text, feature_version=(3, 11))
    assert text.startswith("# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC\n#\n"
                           "# SPDX-License-Identifier: GPL-2.0-or-later\n")
    assert len(text.splitlines()) <= 300


@pytest.mark.parametrize("path", FILES, ids=_id)
def test_only_glue_and_init_unreal_import_unreal_and_nothing_leaves_the_standard_library(path):
    """UP-PL-2: standard library only; ``unreal`` only in ``glue/`` and ``init_unreal.py``."""
    tops = set(_tops(ast.parse(path.read_text(encoding="utf-8"))))
    allowed = set(sys.stdlib_module_names) | {"sethlans_unreal"}
    if _may_import_unreal(path):
        allowed.add("unreal")
    assert tops <= allowed, tops - allowed
