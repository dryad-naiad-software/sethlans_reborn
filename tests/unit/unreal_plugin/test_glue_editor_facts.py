# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the editor reports about its project (UP-PF-1)."""
import importlib
import json
import os


LONG_VERSION = "5.8.4-58902052+++UE5+Release-5.8"


def _facts(plugin):
    return importlib.import_module("sethlans_unreal.glue.editor_facts")


def test_the_project_dir_is_the_uproject_folder_as_a_full_path(ue, plugin):
    """UP-PF-1: a relative ``get_project_file_path`` gives the ``.uproject``'s folder as a full path, without a
    trailing separator."""
    ue.state.project_file = os.path.join("Proj", ".", "Shot.uproject")
    facts = _facts(plugin)
    folder = os.path.dirname(facts.project_file())
    assert facts.project_dir() == folder and os.path.isabs(folder) and folder.endswith("Proj")
    assert os.path.basename(facts.project_file()) == "Shot.uproject"


def test_an_editor_with_no_project_has_no_project_file(ue, plugin):
    """UP-PF-1: an empty path is no project, never the engine folder."""
    facts = _facts(plugin)
    assert facts.project_file() is None and facts.project_dir() == ""
    assert facts.read(()).project_file == "" and facts.read(()).uproject is None


def test_dirty_packages_are_de_duplicated_and_sorted(ue, plugin):
    """UP-PF-1: content and map packages together, each name once."""
    ue.state.dirty_content, ue.state.dirty_maps = ["/Game/B", "/Game/A"], ["/Game/B", "/Game/C"]
    assert _facts(plugin).dirty_packages() == ("/Game/A", "/Game/B", "/Game/C")


def test_read_gathers_the_facts(ue, plugin, tmp_path, monkeypatch):
    """UP-PF-1: the version as returned, the stamp, the jobs as given and the ``.uproject`` and plugin facts."""
    project = tmp_path / "Shot"
    (project / "Plugins" / "Tool").mkdir(parents=True)
    (project / "Shot.uproject").write_text(json.dumps({"Plugins": [{"Name": "Foo", "Enabled": True}]}))
    (project / "Plugins" / "Tool" / "Tool.uplugin").write_text("{}")
    facts = _facts(plugin)
    monkeypatch.setattr(facts, "project_file", lambda: str(project / "Shot.uproject"))
    jobs = (importlib.import_module("sethlans_unreal.glue.queue_facts").read(),)
    ue.state.dirty_maps = ["/Game/M"]
    result = facts.read(jobs)
    assert (result.engine_version, result.project_dir, result.build_stamp) == (LONG_VERSION, str(project), "dev")
    assert result.jobs is jobs and result.dirty_packages == ("/Game/M",)
    assert result.uproject.enabled_plugins == ("Foo",) and result.uproject_error == ""
    assert result.project_plugins == (("Tool", False),)


def test_a_bad_uproject_is_reported_not_raised(ue, plugin, tmp_path, monkeypatch):
    """UP-PF-1: an unreadable ``.uproject`` gives ``uproject_error`` and no ``uproject``."""
    (tmp_path / "Shot.uproject").write_text("not json")
    facts = _facts(plugin)
    monkeypatch.setattr(facts, "project_file", lambda: str(tmp_path / "Shot.uproject"))
    result = facts.read(())
    assert result.uproject is None and result.uproject_error
