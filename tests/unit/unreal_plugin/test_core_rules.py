# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The plugin's Python files follow the plugin's rules (UP-PL-2, test 12)."""
import ast
import json
import re
import sys
from pathlib import Path

from tests._unreal_plugin_tree import PLUGIN_PYTHON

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
    """UP-PL-2: the checks of every file below are not empty."""
    assert any(path.parent.name == "core" for path in FILES)


def test_every_plugin_file_parses_as_python_3_11_and_follows_the_file_rules(subtests):
    """UP-PL-2: parses as 3.11; SPDX header; at most 300 lines."""
    for path in FILES:
        with subtests.test(file=_id(path)):
            text = path.read_text(encoding="utf-8")
            ast.parse(text, feature_version=(3, 11))
            assert text.startswith("# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC\n#\n"
                                   "# SPDX-License-Identifier: GPL-2.0-or-later\n")
            assert len(text.splitlines()) <= 300


def test_only_glue_and_init_unreal_import_unreal_and_nothing_leaves_the_standard_library(subtests):
    """UP-PL-2: standard library only; ``unreal`` only in ``glue/`` and ``init_unreal.py``."""
    for path in FILES:
        with subtests.test(file=_id(path)):
            tops = set(_tops(ast.parse(path.read_text(encoding="utf-8"))))
            allowed = set(sys.stdlib_module_names) | {"sethlans_unreal"}
            if _may_import_unreal(path):
                allowed.add("unreal")
            assert tops <= allowed, tops - allowed


NAMES_FILE = Path(__file__).resolve().parents[1] / "worker" / "unreal" / "ue_api" / "ue_api_names.json"
PLUGIN_FOLDER = re.compile(r"(?:^|\s)Plugins/(?:[^;\s]*?/)?([^/;\s]+)/Source/")


def _script_plugin_folders():
    data = json.loads(NAMES_FILE.read_text(encoding="utf-8"))
    folders = set()
    for table in data["names"].values():
        for entry in table.values():
            if "scripts" in entry["used_by"] and "Plugins/" in entry["source"]:
                found = PLUGIN_FOLDER.findall(entry["source"])
                assert found, entry["source"]
                folders.update(found)
    return folders


def test_the_plugins_the_worker_scripts_use_are_farm_plugins_or_come_in_through_them(plugin):
    """UP-PF-E17: every plugin folder behind a name the worker's scripts use is in FARM_PLUGINS or enabled by
    MovieRenderPipeline's own list; a script that starts using another plugin fails here."""
    rules = plugin.core("rules")
    allowed = {*rules.FARM_PLUGINS, *rules.VIA_MOVIE_RENDER_PIPELINE}
    found = _script_plugin_folders()
    assert "MovieRenderPipeline" in found  # the scan reads real entries
    assert found <= allowed
