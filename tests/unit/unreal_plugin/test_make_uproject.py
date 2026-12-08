# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The throwaway test project's ``.uproject`` writer (UP-BLD-4; tests never write into ``Unreal Projects``)."""

import ast
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "tests" / "unreal_plugin" / "in_editor" / "make_uproject.py"


def _load():
    spec = importlib.util.spec_from_file_location("_make_uproject_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_uproject = _load()
FIXTURE_FILLER = SCRIPT.with_name("make_project.py")


@pytest.mark.parametrize("protected", ["Unreal Projects", "unreal projects"])
def test_refuses_a_folder_inside_unreal_projects(tmp_path, protected):
    """UP-BLD-4: a path with an ``Unreal Projects`` component (any case) is refused and nothing is created."""
    folder = tmp_path / protected / "Fixture"
    with pytest.raises(ValueError):
        make_uproject.write_uproject(folder)
    assert not (tmp_path / protected).exists()


def test_refuses_a_folder_that_holds_files(tmp_path):
    """UP-BLD-4: a folder with files in it is never used; its file is untouched and no ``.uproject`` appears."""
    (tmp_path / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(ValueError):
        make_uproject.write_uproject(tmp_path)
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert not list(tmp_path.glob("*.uproject"))


def test_writes_a_uproject_without_plugins_or_modules(tmp_path):
    """UP-BLD-4: the project is empty, with no plugin list and no C++ modules; the plugin enables itself."""
    folder = tmp_path / "Fixture"
    path = make_uproject.write_uproject(folder)
    assert path == folder / "SethlansFixture.uproject"
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body["EngineAssociation"] == "5.8"
    assert "Plugins" not in body and "Modules" not in body


def test_fixture_maker_accepts_only_this_description():
    """UP-BLD-4: the fixture maker's Description constant equals the writer's, so its refusal recognises the
    project the writer makes."""
    tree = ast.parse(FIXTURE_FILLER.read_text(encoding="utf-8"))
    found = [node.value.value for node in ast.walk(tree)
             if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
             and any(isinstance(t, ast.Name) and t.id == "FIXTURE_DESCRIPTION" for t in node.targets)]
    assert found == [make_uproject.DESCRIPTION]
