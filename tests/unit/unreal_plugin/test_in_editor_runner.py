# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The real-editor runner's pure parts (tests 21-23): no Unreal, no editor is started."""
import importlib
import json
import socket
import ssl
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from sethlans_worker_agent.unreal_executor import farm_defaults

from tools.unreal_plugin_builder.errors import BuildRefused

IN_EDITOR = Path(__file__).resolve().parents[3] / "tests" / "unreal_plugin" / "in_editor"
MODULES = ("editor_runs", "editor_install", "editor_exit", "editor_farm", "editor_loopback", "run_in_editor",
           "make_uproject")


@pytest.fixture
def editor(monkeypatch):
    """The runner's modules imported from their folder, removed from ``sys.modules`` afterwards."""
    monkeypatch.syspath_prepend(str(IN_EDITOR))
    loaded = SimpleNamespace(**{name: importlib.import_module(name) for name in MODULES})
    yield loaded
    for name in MODULES + ("_report",):
        sys.modules.pop(name, None)


def _write_report(tmp_path, **body):
    path = tmp_path / "report.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def test_a_stale_build_zip_is_refused(editor, world, tmp_path):
    """UP-BLD-3: a build zip made from other source is refused with the rebuild hint; a current one is taken."""
    stale, current = tmp_path / "stale.zip", tmp_path / "current.zip"
    stale.write_bytes(world.build_zip(digest="0" * 64))
    current.write_bytes(world.build_zip())
    with pytest.raises(BuildRefused, match=r"rebuild the plugin binaries: tools/build_unreal_plugin\.py"):
        editor.editor_install.read_build_zip(stale, "Win64", world.digest)
    _data, info = editor.editor_install.read_build_zip(current, "Win64", world.digest)
    assert info["source_digest"] == world.digest
    (tmp_path / "junk.zip").write_bytes(b"not a zip")
    with pytest.raises(BuildRefused, match="not a plugin build"):
        editor.editor_install.read_build_zip(tmp_path / "junk.zip", "Win64", world.digest)


def test_the_installed_plugin_is_the_assembled_zip_with_the_builds_stamp(editor, world, tmp_path):
    """UP-PL-4, UP-CPP-3: the tests run the shipped Python and ``_build.py`` of the assembly, in the project's
    ``Plugins/``; an entry outside that folder is refused."""
    path = tmp_path / "build.zip"
    path.write_bytes(world.build_zip())
    data, info = editor.editor_install.read_build_zip(path, "Win64", world.digest)
    project = tmp_path / "project"
    plugin = editor.editor_install.extract(editor.editor_install.plugin_zip(data, info, "Win64"), project)
    assert plugin == project / "Plugins" / "SethlansUnreal" and (plugin / "SethlansUnreal.uplugin").is_file()
    build_py = (plugin / "Content" / "Python" / "sethlans_unreal" / "_build.py").read_text(encoding="utf-8")
    assert f'SOURCE_DIGEST = "{world.digest}"' in build_py
    from shared.deterministic_zip import zip_bytes
    with pytest.raises(BuildRefused, match="outside"):
        editor.editor_install.extract(zip_bytes({"Other/x.txt": b"x"}), project)


def test_a_work_folder_in_unreal_projects_is_refused(editor, tmp_path):
    """UP-BLD-3 and the hard rules: no run writes into an artist's ``Unreal Projects`` folder (any case)."""
    for name in ("Unreal Projects", "unreal projects"):
        with pytest.raises(BuildRefused, match="Unreal Projects"):
            editor.run_in_editor.checked_work(tmp_path / name / "w", tmp_path / "engine")
    assert editor.run_in_editor.checked_work(tmp_path / "w", tmp_path / "engine") == (tmp_path / "w").resolve()


@pytest.mark.parametrize("text", ["", "20", "21,24", "21,x"])
def test_the_tests_option_refuses_unknown_tests(editor, text):
    """Spec, runner arguments: ``--tests`` names tests 21, 22 or 23 only."""
    with pytest.raises(BuildRefused, match="--tests"):
        editor.run_in_editor.parse_tests(text)


def test_the_tests_option_sorts_and_dedupes(editor):
    """Spec, runner arguments: ``--tests 23,21,21`` runs 21 and 23 once each."""
    assert editor.run_in_editor.parse_tests("23,21,21") == (21, 23)


def test_a_pass_with_a_part_skipped_is_never_a_plain_pass(editor):
    """Spec, test 23: a skipped farm launch (not Windows) is reported as not everything ran."""
    line = editor.run_in_editor.result_line
    assert line(21, True, "") == "test 21: passed"
    skipped = line(23, True, "skipped: Windows only")
    assert skipped != "test 23: passed" and "skipped: Windows only" in skipped
    assert line(22, False, "x") == "test 22: failed: x"


def test_a_report_is_judged_by_its_file_only(editor, tmp_path):
    """UP-BLD-4 (as the load test): a missing report, ``ok`` false, a failing check (named) and another test's report
    fail; a whole report passes; the fixture's own report (``errors``, no checks) is judged by ``ok``."""
    judge = editor.editor_runs.judge
    assert judge(tmp_path / "none.json", 21) == (False, "the run wrote no readable report")
    good = [{"name": "a", "ok": True, "detail": ""}]
    assert judge(_write_report(tmp_path, test=21, ok=True, checks=good), 21) == (True, "")
    passed, why = judge(_write_report(tmp_path, test=21, ok=False, checks=good), 21)
    assert not passed and "says not ok" in why
    bad = good + [{"name": "the seven jobs", "ok": False, "detail": "job names ['x']"}]
    passed, why = judge(_write_report(tmp_path, test=21, ok=True, checks=bad), 21)
    assert not passed and "the seven jobs: job names ['x']" in why
    assert not judge(_write_report(tmp_path, test=22, ok=True, checks=good), 21)[0]
    assert not judge(_write_report(tmp_path, test=21, ok=True, checks=[]), 21)[0]
    assert judge(_write_report(tmp_path, ok=True, errors=[]), None) == (True, "")
    assert judge(_write_report(tmp_path, ok=False, errors=["map: boom"]), None) == (False, "map: boom")


def test_the_log_check_finds_only_a_plugin_line(editor):
    """UP-PL-3: a ``LogPython`` line with ``Sethlans:`` is the plugin talking; the plugin's name elsewhere is not."""
    find = editor.editor_runs.sethlans_log_line
    assert find("LogPython: editor test 23: ok\nLogTemp: Sethlans: x\nSethlans plugin loaded") == ""
    assert find("a\n[2026.12.11][0]LogPython: Sethlans: the plugin did not start\nb").startswith("[2026")


def test_the_editor_runs_load_the_plugin_and_use_no_gpu(editor, tmp_path):
    """UP-PL-3, UP-MW-1: the runs are ``-nullrhi``, never ``-DisablePlugins`` (the plugin must be there to be tested),
    with private Zen and the isolation flag; the ``-game`` run queues its script as an ``-ExecCmds`` ``py`` command.
    #739: both command lines carry the crash report switch exactly once."""
    s = SimpleNamespace(root=str(tmp_path / "UE"), platform="Win64", uproject=tmp_path / "p" / "P.uproject",
                        cache_dir=tmp_path / "cache")
    for argv in (editor.editor_runs.commandlet_argv(s, "S.py", "e.log", 8701),
                 editor.editor_runs.game_argv(s, "S.py", "e.log", 8701)):
        assert [argv.count(flag) for flag in farm_defaults.CRASH_REPORT_FLAGS] == [1]
        assert "-nullrhi" in argv and "-notraceserver" in argv and "-RenderOffscreen" not in argv
        assert not any(a.lower().startswith("-disableplugins") for a in argv)
        assert sum(a.startswith("-ZenDataPath=") for a in argv) == 1 and any(":DesiredPort=8701" in a for a in argv)
    game = editor.editor_runs.game_argv(s, "S.py", "e.log", 8701)
    assert "-game" in game and "-ExecCmds=py S.py,quit" in game and not any("-run=" in a for a in game)


def test_wait_for_stops_at_the_deadline_without_sleeping(editor):
    """UP-SND-3, UP-BLD-3: the wait before the next launch is bounded (no hang on a Zen server that stays)."""
    now, naps = [0.0], []
    sleep = lambda seconds: (naps.append(seconds), now.__setitem__(0, now[0] + seconds))  # noqa: E731
    assert not editor.editor_runs.wait_for(lambda: False, 3, sleep, lambda: now[0], interval=1)
    assert naps == [1, 1, 1]
    assert editor.editor_runs.wait_for(lambda: True, 3, sleep, lambda: now[0])


def test_the_exit_run_needs_a_cancelled_child(editor):
    """UP-SND-3: end-of-file on the child's stdin must end it ``cancelled``; any other state, or none, fails."""
    judge = editor.editor_exit.judge_exit
    assert judge({"state": "cancelled"}) == (True, "")
    for status in ({"state": "failed"}, {"state": "running"}, {}, None):
        assert not judge(status)[0]


def test_the_listener_completes_the_handshake_and_notes_the_first_bytes(editor, tmp_path):
    """UP-NET-2: the exit run's TLS listener lets a client finish the handshake, notes its first bytes and holds the
    connection without answering."""
    with editor.editor_loopback.Listener(tmp_path / "tls") as listener:
        host, port = listener.url.removeprefix("https://").split(":")
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        with socket.create_connection((host, int(port)), timeout=10) as raw, context.wrap_socket(raw) as tls:
            assert not listener.got_request.is_set()
            tls.sendall(b"GET / HTTP/1.1\r\n\r\n")
            assert listener.got_request.wait(10)
            tls.settimeout(0.2)
            with pytest.raises(socket.timeout):
                tls.recv(1)
    assert len(listener.fingerprint) == 64


def test_the_farm_launch_judges(editor):
    """UP-MW-1: the control run must fail loading the broken module; the flagged run must not mount the plugin and
    must pass the worker's result check."""
    farm = editor.editor_farm
    assert farm.judge_control(1, f"x {farm.LOAD_FAILURE} 'y'") == (True, "")
    assert not farm.judge_control(0, farm.LOAD_FAILURE)[0] and not farm.judge_control(1, "no line")[0]
    assert farm.judge_flagged("LogPlugin: Mounting Engine plugin X", True, "") == (True, "")
    assert not farm.judge_flagged(f"{farm.MOUNT_LINE}\n", True, "")[0]
    assert "boom" in farm.judge_flagged("", False, "boom")[1]
    uproject = farm.farm_uproject({"FileVersion": 3})
    assert [p["Name"] for p in uproject["Plugins"]] == ["MovieRenderPipeline"]
    assert farm.without_disable_plugins(["a", "-DisablePlugins=SethlansUnreal", "-b"]) == ["a", "-b"]


@pytest.mark.skipif(sys.platform != "win32", reason="the worker's launch command is Windows only")
def test_the_worker_prep_command_builds_for_the_copy_project_and_the_control_drops_one_token(editor, tmp_path):
    """UP-MW-1: ``command.build_prep`` accepts the copy project and the scripts under the cache folder; the control
    run's argv is the same minus the single ``-DisablePlugins=`` token."""
    root = tmp_path / "ue"
    cache = tmp_path / "cache"
    scripts = cache / "scripts"  # the prep's -script= must lie under the cache folder
    s = SimpleNamespace(root=str(root), platform="Win64", cache_dir=cache)
    fixture = {"assets": {"map": "/Game/F/Map.Map", "sequence": "/Game/F/Seq.Seq", "preset": "/Game/F/P.P"}}
    cache.mkdir()
    launch, params, result = editor.editor_farm.prep_launch(s, tmp_path / "p" / "P.uproject", scripts, fixture,
                                                            cache / "run", 8701)
    flags = [a for a in launch.args if a.lower().startswith("-disableplugins=")]
    assert flags == ["-DisablePlugins=SethlansUnreal"] and launch.env["SETHLANS_UE_JOB_PARAMS"]
    assert len(editor.editor_farm.without_disable_plugins(launch.args)) == len(launch.args) - 1
    assert params.map == "/Game/F/Map.Map" and result.name == "prep_result.json"


def test_the_per_user_folder_check_is_strict(tmp_path):
    """UP-NET-2: the folder the plugin resolves must lie strictly inside the scratch folder; a sibling with the same
    name prefix, the folder itself and another place fail (the script writes nothing before this passes)."""
    sys.path.insert(0, str(IN_EDITOR))
    try:
        report = importlib.import_module("_report")
    finally:
        sys.path.remove(str(IN_EDITOR))
        sys.modules.pop("_report", None)
    work = tmp_path / "w"
    (work / "cache").mkdir(parents=True)
    assert report.path_inside(work / "cache" / "Sethlans", work)
    assert not report.path_inside(tmp_path / "w2" / "x", work) and not report.path_inside(work, work)
    assert not report.path_inside(tmp_path / "elsewhere", work)


def test_a_folder_outside_the_work_folder_is_never_deleted(editor, tmp_path):
    """Hard rules: the delete before test 23 is refused for a folder outside ``<work>``; one inside goes."""
    work, outside, inside = tmp_path / "w", tmp_path / "real" / "Sethlans", tmp_path / "w" / "p" / "Sethlans"
    for folder in (outside, inside):
        (folder / "unreal-plugin").mkdir(parents=True)
    s = SimpleNamespace(work=work)
    with pytest.raises(editor.run_in_editor.BuildFailed, match="refusing to delete"):
        editor.run_in_editor.remove_inside_work(s, outside)
    assert outside.is_dir()
    editor.run_in_editor.remove_inside_work(s, inside)
    assert not inside.exists()
