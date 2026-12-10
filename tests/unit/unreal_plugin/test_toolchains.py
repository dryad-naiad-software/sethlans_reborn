# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-BLD-2 and UP-BLD-3: the pinned inputs, the engine build check, the toolchain log parse and the work folder."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from shared.unreal.builds import SUPPORTED_SERIES
from tests.unit.unreal_plugin._build_fakes import (COMMIT, OTHER_MSVC_LINE, REPO, TOOLCHAIN_LINE, WIN,
                                                   fake_engine)
from tools.unreal_plugin_builder import info, scratch, toolchains
from tools.unreal_plugin_builder.errors import BuildFailed, BuildRefused

FILE = REPO / "unreal_plugin" / "toolchains.json"
PINS = toolchains.load(FILE)


def test_pinned_series_equal_the_supported_series():
    """UP-BLD-2: adding a worker engine series fails here until a plugin build is pinned for it."""
    assert {tuple(int(p) for p in series.split(".")) for series, _platform in PINS} == set(SUPPORTED_SERIES)


def test_windows_pin_carries_the_probe_values():
    got = (WIN.engine_build, WIN.toolchain["msvc_tools"], WIN.debug_suffixes)
    assert got == ("5.8.4-58902052", "14.44.35207", (".pdb",))


def test_a_platform_with_no_entry_is_refused():
    with pytest.raises(BuildRefused, match="no pinned toolchain for UE 5.8 Linux"):
        toolchains.pinned(PINS, "5.8", "Linux")


@pytest.mark.parametrize("change", [lambda d: d.update(schema=2), lambda d: d.update(extra=1),
                                    lambda d: d["series"].update({"5": {}}),
                                    lambda d: d["series"]["5.8"]["Win64"].update(extra=1),
                                    lambda d: d.update(series=[]),
                                    lambda d: d["series"]["5.8"].update(Linux=5)])
def test_the_reader_refuses_another_schema_an_unknown_key_and_a_bad_series(tmp_path, change):
    data = json.loads(FILE.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "toolchains.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(BuildRefused):
        toolchains.load(path)


def test_the_engine_build_is_read_from_build_version(tmp_path):
    assert toolchains.check_engine(fake_engine(tmp_path), "5.8", WIN) == "5.8.4-58902052"


@pytest.mark.parametrize("build", ["5.8.3-58902052", "5.8.4-1"])
def test_another_engine_build_is_refused(tmp_path, build):
    with pytest.raises(BuildRefused, match="pinned build"):
        toolchains.check_engine(fake_engine(tmp_path, build), "5.8", WIN)


def test_another_engine_series_is_refused(tmp_path):
    with pytest.raises(BuildRefused, match="not a UE 5.8 build"):
        toolchains.check_engine(fake_engine(tmp_path, "5.9.0-1"), "5.8", WIN)


def test_an_engine_without_installed_build_txt_is_refused(tmp_path):
    engine = fake_engine(tmp_path)
    (engine / "Engine" / "Build" / "InstalledBuild.txt").unlink()
    with pytest.raises(BuildRefused, match="installed build"):
        toolchains.check_engine(engine, "5.8", WIN)


def test_a_work_folder_with_whitespace_or_shell_characters_is_refused_on_the_resolved_path(tmp_path, monkeypatch):
    """UP-BLD-4: the check reads the resolved path (a relative ``--work`` under a folder with a space) and refuses
    what ``RunUAT.bat`` (cmd.exe) would read as more than a path."""
    with pytest.raises(BuildRefused, match="whitespace"):
        scratch.check_work_dir(tmp_path / "my work", tmp_path / "engine", tmp_path / "repo")
    (tmp_path / "my dir").mkdir()
    monkeypatch.chdir(tmp_path / "my dir")
    with pytest.raises(BuildRefused, match="whitespace"):
        scratch.check_work_dir("work", tmp_path / "engine", tmp_path / "repo")
    with pytest.raises(BuildRefused, match="whitespace"):
        scratch.check_work_dir(tmp_path / "a&b", tmp_path / "engine", tmp_path / "repo")


def test_the_toolchain_line_of_the_probe_passes():
    toolchains.check_toolchain(f"x\n{TOOLCHAIN_LINE}\n{TOOLCHAIN_LINE}\ny\n", "Win64", WIN)


def test_the_toolchain_error_lists_the_lines_that_were_found():
    other = "Using Visual Studio 2022 toolchain (somewhere)"
    with pytest.raises(BuildFailed, match="toolchain lines found: .*Visual Studio 2022"):
        toolchains.check_toolchain("noise\n" + other + "\n", "Win64", WIN)


@pytest.mark.parametrize("log,why", [("nothing here\n", "no toolchain line"),
                                     (f"{TOOLCHAIN_LINE}\n{OTHER_MSVC_LINE}\n", "different toolchain lines"),
                                     (f"{TOOLCHAIN_LINE}\n{TOOLCHAIN_LINE.replace('C:', 'D:')}\n",
                                      "different toolchain lines"),
                                     (f"{OTHER_MSVC_LINE}\n", "msvc_tools is 14.43.34808")])
def test_a_missing_two_or_other_toolchain_line_fails_the_build(log, why):
    with pytest.raises(BuildFailed, match=why):
        toolchains.check_toolchain(log, "Win64", WIN)


@pytest.mark.parametrize("part", ["Unreal Projects", "unreal projects"])
def test_a_work_folder_inside_unreal_projects_is_refused(tmp_path, part):
    with pytest.raises(BuildRefused, match="Unreal Projects"):
        scratch.check_work_dir(tmp_path / part / "work", tmp_path / "engine", tmp_path / "repo")


def test_a_work_folder_in_the_engine_the_plugin_folder_or_not_empty_is_refused(tmp_path):
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "f").write_text("x", encoding="utf-8")
    for work in (tmp_path / "engine" / "w", tmp_path / "repo" / "w", tmp_path / "full"):
        with pytest.raises(BuildRefused):
            scratch.check_work_dir(work, tmp_path / "engine", tmp_path / "repo")
    given = scratch.check_work_dir(tmp_path / "new", tmp_path / "engine", tmp_path / "repo")
    assert given == Path(os.path.realpath(tmp_path / "new"))


def test_git_commit_prefers_github_sha_then_git_and_else_refuses():
    ok = subprocess.CompletedProcess([], 0, stdout=COMMIT.replace("a", "b") + "\n")
    assert info.git_commit(REPO, {"GITHUB_SHA": COMMIT}, run=lambda *a, **k: ok) == COMMIT
    assert info.git_commit(REPO, {"GITHUB_SHA": "short"}, run=lambda *a, **k: ok) == "b" * 40
    with pytest.raises(BuildRefused, match="git commit"):
        info.git_commit(REPO, {}, run=lambda *a, **k: subprocess.CompletedProcess([], 1, stdout=""))
