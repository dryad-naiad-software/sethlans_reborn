# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``init_unreal.py`` and the start-up steps (UP-PL-3, UP-CPP-3, UP-NET-2)."""
import importlib
import runpy
import sys
from types import SimpleNamespace

import pytest

COMMANDLET = '"x.uproject" -run=pythonscript -unattended'
W6 = "Sethlans: The plugin's editor module did not load or is from another build."


def _run_init(plugin):
    runpy.run_path(str(plugin.root / "init_unreal.py"))


def _glue_loaded():
    return [name for name in sys.modules if name.startswith("sethlans_unreal.glue")]


def test_a_commandlet_imports_no_glue_and_logs_nothing(plugin, ue):
    """UP-PL-3: in a commandlet ``init_unreal`` returns before the glue is imported."""
    ue.state.command_line = COMMANDLET
    _run_init(plugin)
    assert _glue_loaded() == [] and ue.state.logs == []


def test_a_command_line_that_cannot_be_read_gives_one_error_line_and_no_glue(plugin, ue, monkeypatch):
    """UP-PL-3: ``get_command_line`` raising is caught: one error line, the glue is not imported."""
    def boom():
        raise OSError("no line")
    monkeypatch.setattr(ue.SystemLibrary, "get_command_line", boom)
    _run_init(plugin)
    assert ue.state.logs == [("error", "Sethlans: the plugin did not start: OSError: no line")]
    assert _glue_loaded() == []


def test_an_editor_starts_the_glue(plugin, ue):
    """UP-PL-3: an interactive editor runs ``startup.start`` (here the stamp matches: nothing is logged)."""
    _run_init(plugin)
    assert "sethlans_unreal.glue.startup" in sys.modules and ue.state.logs == []


def test_a_start_that_raises_gives_one_error_line(plugin, ue, monkeypatch):
    """UP-PL-3: the editor's start-up never gets the exception; one line names its type and text."""
    startup = importlib.import_module("sethlans_unreal.glue.startup")

    def boom():
        raise RuntimeError("boom")
    monkeypatch.setattr(startup, "start", boom)
    _run_init(plugin)
    assert ue.state.logs == [("error", "Sethlans: the plugin did not start: RuntimeError: boom")]


@pytest.mark.parametrize("stamp, warned", [("dev", 0), ("other", 1), (None, 1), ("missing function", 1)])
def test_the_stamp_check_warns_once_when_missing_or_different(plugin, ue, monkeypatch, stamp, warned):
    """UP-CPP-3: equal gives no line; a different stamp, a missing class or a missing function gives W6 once."""
    if stamp == "missing function":
        monkeypatch.setattr(ue, "SethlansUnrealBuildInfo", SimpleNamespace())
    elif stamp is None:
        monkeypatch.delattr(ue, "SethlansUnrealBuildInfo")
    else:
        ue.state.stamp = stamp
    startup = importlib.import_module("sethlans_unreal.glue.startup")
    monkeypatch.setattr(startup, "editor_facts", SimpleNamespace(project_file=lambda: None))
    startup.start()
    assert [kind for kind, text in ue.state.logs if text.startswith(W6)] == ["warning"] * warned
    assert len(ue.state.logs) == warned


@pytest.mark.parametrize("project, folder_error, cleaned", [("Shot/Shot.uproject", False, 1), ("", False, 0),
                                                            ("Shot/Shot.uproject", True, 0)])
def test_start_clears_work_folders_only_with_a_project_and_a_usable_folder(plugin, ue, monkeypatch, tmp_path,
                                                                           project, folder_error, cleaned):
    """UP-NET-2: no project skips the per-user folder step; a folder error is one warning line and the rest is
    skipped; otherwise the outbox is cleaned."""
    startup = importlib.import_module("sethlans_unreal.glue.startup")
    errors = importlib.import_module("sethlans_unreal.core.errors")
    calls = []

    def user_folder():
        if folder_error:
            raise errors.StoreRefused("no folder")
        return str(tmp_path / "per-user")
    monkeypatch.setattr(startup, "user_folder", user_folder)
    monkeypatch.setattr(startup, "check_folder", lambda folder, project_dir: None)
    monkeypatch.setattr(startup, "clean_outbox", lambda folder, now: calls.append(folder))
    ue.state.project_file = project
    startup.start()
    assert len(calls) == cleaned
    assert [kind for kind, _ in ue.state.logs] == (["warning"] if folder_error else [])
