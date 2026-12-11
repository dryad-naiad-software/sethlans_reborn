# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-BLD-3, UP-BLD-4: the build's process handling and the load test, with processes and ports faked."""
import importlib.util
import json
import ntpath
import os
import posixpath
import subprocess
import sys
import types
from types import SimpleNamespace

import pytest

from tests.unit.unreal_plugin import _build_fakes as fakes
from tools.unreal_plugin_builder import load_test, procs
from tools.unreal_plugin_builder.errors import BuildFailed, BuildRefused
from tools.unreal_plugin_builder.procs import RunResult


def _proc(pid, name, cmdline):
    return SimpleNamespace(info={"pid": pid, "name": name, "cmdline": cmdline})


def test_a_running_unreal_zen_or_build_tool_process_refuses_the_build():
    procs.refuse_if_running(lambda attrs: [_proc(1, "python.exe", ["x"]), _proc(2, "dotnet.exe", ["dotnet", "a.dll"])])
    for name, cmd in (("UnrealEditor.exe", []), ("zenserver.exe", []), ("dotnet.exe", ["dotnet", "UnrealBuildTool.dll"])):
        with pytest.raises(BuildRefused, match="running"):
            procs.refuse_if_running(lambda attrs, n=name, c=cmd: [_proc(3, n, c)])


def test_only_unreal_processes_naming_the_work_folder_are_killed(tmp_path):
    work = tmp_path / "work"
    killed = []

    def proc(pid, name, line):
        return SimpleNamespace(info={"pid": pid, "name": name, "cmdline": line}, kill=lambda: killed.append(pid))
    mine = ["zenserver.exe", f"--data-dir={work}\\zen\\data".replace("\\", "/")]
    procs_list = [proc(10, "zenserver.exe", mine), proc(11, "zenserver.exe", ["--data-dir", "elsewhere"]),
                  proc(12, "bash.exe", ["bash", "-c", f"python build.py --work {work}"]),
                  proc(13, "UnrealEditor-Cmd.exe", [f"{work}/loadtest/LoadTest.uproject"])]
    assert procs.kill_ours(work, lambda attrs: procs_list) == (10, 13) and killed == [10, 13]


def test_a_command_line_names_the_work_folder_only_on_a_path_boundary(tmp_path):
    """UP-BLD-4: ``kill_ours`` never matches a longer name, a sibling or another case on a case-sensitive OS."""
    work = tmp_path / "b"
    here = os.path.realpath(work)
    other = os.path.realpath(tmp_path / "builds" / "Game" / "Game.uproject")
    for ending in ("", "/x", "\\x", '"', " --next"):
        assert procs.names_path(f"--data-dir={here}{ending}", work)
    for line in (f"{here}2", other, f"--data-dir={here}-old/x"):
        assert not procs.names_path(line, work)
    assert procs.names_path(here.upper(), work, normcase=ntpath.normcase)  # Windows folds the case
    assert not procs.names_path(here.upper(), work, normcase=posixpath.normcase)  # POSIX does not


class FakeTree:
    def __init__(self):
        self.noted, self.killed = [], 0

    def note(self, pid):
        self.noted.append(pid)

    def kill_all(self):
        self.killed += 1
        return (7,)


def test_a_run_past_its_timeout_is_killed_with_its_tree_and_reported(tmp_path):
    class Hung:
        pid, calls = 99, 0

        def wait(self, timeout=None):
            self.calls += 1
            if self.calls <= 2:
                raise subprocess.TimeoutExpired("x", timeout)
            return -9

        def kill(self):
            pass
    ticks, tree = iter([0, 1, 5]), FakeTree()
    result = procs.run_logged(["x"], {}, tmp_path, tmp_path / "log", 3, tmp_path, popen=lambda *a, **k: Hung(),
                              cleanup=lambda work: (42, 7), tree=tree, clock=lambda: next(ticks))
    assert result == RunResult(None, True, (7, 42)) and tree.noted == [99, 99] and tree.killed == 2


def test_a_root_never_noted_is_still_killed_on_timeout_and_a_stuck_wait_is_reported(tmp_path):
    """UP-BLD-4: the timeout cannot hang, whatever the tree poll saw."""
    class Stuck:
        pid, killed = 99, False

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("x", timeout)  # not even a kill ends it

        def kill(self):
            self.killed = True
    proc, ticks = Stuck(), iter([0, 5])
    result = procs.run_logged(["x"], {}, tmp_path, tmp_path / "log", 3, tmp_path, popen=lambda *a, **k: proc,
                              cleanup=lambda work: (), tree=FakeTree(), clock=lambda: next(ticks))
    assert proc.killed and result.timed_out and "did not end" in result.reasons[0]


def test_the_process_tree_kills_only_a_process_that_was_seen_and_has_the_same_create_time():
    class Proc:
        def __init__(self, pid, created, children=()):
            self.pid, self.created, self.kids, self.killed = pid, created, children, False

        def create_time(self):
            return self.created

        def name(self):
            return "x"

        def children(self, recursive=True):
            return list(self.kids)

        def kill(self):
            self.killed = True
    child, root = Proc(2, 20), Proc(1, 10)
    root.kids = (child,)
    alive = {1: root, 2: child}
    tree = procs.Tree(process=lambda pid: alive[pid])
    tree.note(1)
    alive[2] = Proc(2, 99)  # the PID was reused by another process
    assert tree.kill_all() == (1,) and root.killed and not alive[2].killed


def test_the_load_test_port_is_in_8700_8709_never_8558_and_never_a_worker_slot():
    assert load_test.free_port(listening=lambda port: False, zen_port=8668) == 8700
    assert load_test.free_port(listening=lambda port: port == 8700, zen_port=8702) == 8701  # 8702-8717 are the worker's
    assert load_test.free_port(ports=range(8557, 8560), listening=lambda port: port == 8557, zen_port=8668) == 8559
    with pytest.raises(BuildFailed, match="no free port"):
        load_test.free_port(listening=lambda port: True, zen_port=8668)


def test_the_load_test_does_not_start_while_an_unreal_process_runs(tmp_path, monkeypatch):
    def running(error=None):
        raise error("Unreal, Zen or build-tool processes are running")
    monkeypatch.setattr(load_test.procs, "refuse_if_running", running)
    with pytest.raises(BuildFailed, match="running"):
        load_test.run_load_test(tmp_path, "Win64", tmp_path, tmp_path / "work", tmp_path / "cache", "d", {}, (".pdb",))


def test_the_load_test_judges_the_report_not_the_exit_code(tmp_path):
    report = tmp_path / "report.json"
    assert load_test.judge(report, "d")[0] is False  # no report
    report.write_text(json.dumps({"ok": True, "stamp": "other", "errors": []}), encoding="utf-8")
    assert load_test.judge(report, "d")[0] is False
    report.write_text(json.dumps({"ok": False, "stamp": "d", "errors": ["boom"]}), encoding="utf-8")
    assert "boom" in load_test.judge(report, "d")[1]
    report.write_text(json.dumps({"ok": True, "stamp": "d", "errors": []}), encoding="utf-8")
    assert load_test.judge(report, "d") == (True, "")


def test_the_load_test_project_holds_the_plugin_without_host_project_or_debug_files(tmp_path):
    out = fakes.fake_output(tmp_path / "out")
    uproject = load_test.write_project(tmp_path / "loadtest")
    plugin = load_test.install_plugin(out, uproject, (".pdb",))
    names = {p.relative_to(plugin).as_posix() for p in plugin.rglob("*") if p.is_file()}
    assert names == {"SethlansUnreal.uplugin", "Content/Python/init_unreal.py", "Binaries/Win64/UnrealEditor.modules",
                     "Binaries/Win64/UnrealEditor-SethlansUnreal.dll"}
    assert json.loads(uproject.read_text("utf-8"))["Description"] == "Sethlans plugin load test"


def test_the_load_test_command_is_the_isolated_commandlet_on_a_free_port(tmp_path):
    argv = load_test.editor_argv(tmp_path, "Win64", "p.uproject", "check.py", "e.log", tmp_path / "cache", 8701)
    flags = {"-run=pythonscript", "-script=check.py", "-nullrhi", "-notraceserver", "-unattended"}
    assert argv[0].endswith("UnrealEditor-Cmd.exe") and flags <= set(argv)
    assert any(a.startswith("-ZenDataPath=") for a in argv) and "-SharedDataCachePath=None" in argv
    assert not any(a.startswith("-DisablePlugins") for a in argv)  # the plugin must load


def test_the_load_check_reports_the_stamp_and_always_writes_its_report(tmp_path, monkeypatch):
    unreal = types.ModuleType("unreal")
    unreal.SethlansUnrealBuildInfo = types.SimpleNamespace(get_build_stamp=lambda: "digest")
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    monkeypatch.setitem(sys.modules, "sethlans_unreal", types.ModuleType("sethlans_unreal"))

    def run(digest):
        report = tmp_path / f"{digest}.json"
        monkeypatch.setenv("SETHLANS_LOAD_CHECK_REPORT", str(report))
        monkeypatch.setenv("SETHLANS_LOAD_CHECK_DIGEST", digest)
        spec = importlib.util.spec_from_file_location("_ue_load_check_under_test", load_test.CHECK_SCRIPT)
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
        return json.loads(report.read_text("utf-8"))
    assert run("digest") == {"ok": True, "stamp": "digest", "has_class": True, "imported": True, "errors": []}
    assert run("other")["ok"] is False
    del unreal.SethlansUnrealBuildInfo
    missing = run("digest")
    assert missing["ok"] is False and missing["has_class"] is False and missing["errors"]


def test_an_aborted_run_kills_its_tree_and_reraises(tmp_path):
    """UP-BLD-3: an exception while waiting (Ctrl+C, a bug) leaves nothing running."""
    class Proc:
        pid, killed = 99, False

        def wait(self, timeout=None):
            if self.killed:
                return -9
            raise KeyboardInterrupt

        def kill(self):
            self.killed = True
    proc, tree, swept = Proc(), FakeTree(), []
    with pytest.raises(KeyboardInterrupt):
        procs.run_logged(["x"], {}, tmp_path, tmp_path / "log", 3, tmp_path, popen=lambda *a, **k: proc,
                         cleanup=lambda work: swept.append(work) or (), tree=tree)
    assert proc.killed and tree.killed == 1
    assert swept == [tmp_path]  # the leftover sweep runs on abort too


def test_a_failing_sweep_on_abort_does_not_hide_the_original_exception(tmp_path):
    """UP-BLD-3: an error in the leftover sweep never replaces the exception that aborted the run."""
    class Proc:
        pid = 99

        def wait(self, timeout=None):
            raise KeyboardInterrupt

        def kill(self):
            pass

    def broken(work):
        raise OSError("sweep failed")
    with pytest.raises(KeyboardInterrupt):
        procs.run_logged(["x"], {}, tmp_path, tmp_path / "log", 3, tmp_path, popen=lambda *a, **k: Proc(),
                         cleanup=broken, tree=FakeTree())
