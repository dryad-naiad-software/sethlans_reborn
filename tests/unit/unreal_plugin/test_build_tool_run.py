# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-BLD-3 and UP-BLD-5: the build tool's flow with the engine, the isolation and the load test faked: two clean
builds from scratch copies, the toolchain check, the byte compare, the load test, exit codes and the end check."""
import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from tests.unit.unreal_plugin import _build_fakes as fakes
from tools import build_unreal_plugin as tool
from tools.unreal_plugin_builder import scratch, uat
from tools.unreal_plugin_builder.procs import RunResult


class FakeUat:
    """Stands for ``RunUAT BuildPlugin``: writes the log and a build output; ``dll`` differs per build number."""

    def __init__(self, logs=(fakes.TOOLCHAIN_LINE,), code=0, dll=lambda n: b"dll", into_repo=False,
                 pdb=lambda n: b"pdb", killed=()):
        self.logs, self.code, self.dll, self.into_repo, self.pdb, self.calls = logs, code, dll, into_repo, pdb, []
        self.killed = killed

    def __call__(self, root, platform, uplugin, package_dir, uat_args, env, work, log_path, timeout=0):
        n = len(self.calls) + 1
        self.calls.append({"uplugin": uplugin, "args": uat_args, "package": package_dir})
        log_path.write_text("\n".join(self.logs) + "\n", encoding="utf-8")
        if self.into_repo:
            (tool.PLUGIN_DIR / "Config").mkdir()
            (tool.PLUGIN_DIR / "Config" / "FilterPlugin.ini").write_text("[x]\n", encoding="utf-8")
        fakes.fake_output(package_dir, dll=self.dll(n), pdb=self.pdb(n))
        return RunResult(self.code, False, self.killed)


class FakeWatch:
    """The write check, with nothing on disk to watch."""
    forbidden = []

    def __init__(self, *args, **kwargs):
        self.args = args

    def start(self):
        pass

    def finish(self):
        return list(FakeWatch.forbidden)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A fake engine, a copy of the plugin as the repository's, and no real process, profile or Unreal."""
    monkeypatch.setattr(tool, "PLUGIN_DIR", fakes.copy_plugin(tmp_path / "repo" / "SethlansUnreal"))
    monkeypatch.setattr(tool, "PLUGIN_ROOT", tmp_path / "repo")
    monkeypatch.setattr(tool.toolchains, "host_platform", lambda platform=None: "Win64")
    monkeypatch.setattr(tool.procs, "refuse_if_running", lambda: None)
    monkeypatch.setattr(tool.user_state, "ensure_profile", lambda profile: 0)
    monkeypatch.setattr(tool.user_state, "check_known_folders", lambda profile: SimpleNamespace(ok=True, reason=""))
    monkeypatch.setattr(tool.uat, "build_env", lambda profile, uba, platform: tool.user_state.isolation_env(profile))
    monkeypatch.setenv("GITHUB_SHA", fakes.COMMIT)
    monkeypatch.setattr(tool.load_test, "run_load_test", lambda *a, **k: (True, ""))
    monkeypatch.setattr(tool.watch, "Watch", FakeWatch)
    return SimpleNamespace(engine=fakes.fake_engine(tmp_path / "engine"), work=tmp_path / "work", out=tmp_path / "out",
                           monkeypatch=monkeypatch)


def _run(env, capsys, fake_uat):
    env.monkeypatch.setattr(tool.uat, "run_build", fake_uat)
    code = tool.main(["--work", str(env.work), "--out", str(env.out), "--engine-root", str(env.engine)])
    captured = capsys.readouterr()
    env.stderr = captured.err
    return code, json.loads(captured.out.strip().splitlines()[-1])


def test_two_clean_builds_from_scratch_copies_give_the_build_zip(env, capsys):
    fake_uat = FakeUat(killed=(5, 6))
    code, summary = _run(env, capsys, fake_uat)
    assert code == 0 and summary["ok"] is True
    assert "killed leftover processes after build 1: [5, 6]" in env.stderr  # UP-BLD-4: reported on a normal exit
    zip_path = env.out / f"unreal-plugin-ue5.8-Win64-{summary['source_digest'][:16]}.zip"
    assert summary["zip"] == str(zip_path) and zip_path.is_file()
    first, second = fake_uat.calls  # both builds at the same two paths, never the repository's folder
    assert first["uplugin"] == second["uplugin"] == env.work / "build" / "SethlansUnreal" / "SethlansUnreal.uplugin"
    assert first["package"] == second["package"] == env.work / "build" / "package"
    assert (env.work / "out1").is_dir() and (env.work / "out2").is_dir() and not (env.work / "build" / "package").exists()
    assert all(c["args"] == fakes.WIN.uat_args for c in fake_uat.calls)
    stamp = (env.work / "build/SethlansUnreal/Source/SethlansUnreal/Private/SethlansBuildStamp.inl").read_text("utf-8")
    assert f'TEXT("{summary["source_digest"]}")' in stamp
    with zipfile.ZipFile(io.BytesIO(zip_path.read_bytes())) as archive:
        info = json.loads(archive.read("build-info.json"))
    assert info["source_digest"] == summary["source_digest"] and info["git_commit"] == fakes.COMMIT


def test_builds_that_differ_only_in_debug_files_pass(env, capsys):
    """UP-BLD-5: only the debug files may differ between the two builds."""
    code, _summary = _run(env, capsys, FakeUat(pdb=lambda n: b"pdb%d" % n))
    assert code == 0


def test_a_write_outside_the_scratch_folder_fails_the_run(env, capsys):
    env.monkeypatch.setattr(FakeWatch, "forbidden", ["changed: some settings file"])
    code, summary = _run(env, capsys, FakeUat())
    assert code == 1 and "some settings file" in summary["error"] and not env.out.exists()


def test_a_failed_build_and_a_forbidden_write_are_both_reported(env, capsys):
    """The write check runs after any failure; its result joins the other reason."""
    env.monkeypatch.setattr(FakeWatch, "forbidden", ["changed: some settings file"])
    code, summary = _run(env, capsys, FakeUat(code=1))
    assert code == 1 and "build 1 exited with 1" in summary["error"] and "some settings file" in summary["error"]


def test_a_failing_write_check_does_not_hide_the_other_reasons(env, capsys):
    """UP-BLD-4: ``finish()`` raising joins the build's reason, and the FilterPlugin end check still runs."""
    def broken_finish(self):
        raise tool.BuildFailed("the registry key could not be exported")
    env.monkeypatch.setattr(FakeWatch, "finish", broken_finish)
    code, summary = _run(env, capsys, FakeUat(code=1, into_repo=True))
    assert code == 1 and summary["ok"] is False
    for part in ("build 1 exited with 1", "could not be exported", "a build ran on the repository folder"):
        assert part in summary["error"]


def test_the_build_configuration_keeps_uba_local_and_remote_help_off(tmp_path):
    path = scratch.write_ubt_config(tmp_path, tmp_path / "uba")
    text = path.read_text("utf-8")
    assert "<Host>127.0.0.1</Host>" in text and "<bDisableRemote>true</bDisableRemote>" in text
    assert path.parent.name == "UnrealBuildTool" and path.parent.parent.name == "Unreal Engine"


def test_a_uba_listening_line_on_loopback_warns(env, capsys):
    """UP-BLD-4: a loopback address is a warning only."""
    code, _summary = _run(env, capsys, FakeUat(logs=(fakes.TOOLCHAIN_LINE, "Listening on 127.0.0.1:1345")))
    assert code == 0 and "Listening on 127.0.0.1:1345" in env.stderr


def test_a_uba_listening_line_beyond_loopback_fails_the_build(env, capsys):
    """UP-BLD-4: UBA must not be reachable from the network."""
    code, summary = _run(env, capsys, FakeUat(logs=(fakes.TOOLCHAIN_LINE, "Listening on 0.0.0.0:1345")))
    assert code == 1 and "Listening on 0.0.0.0:1345" in summary["error"] and not env.out.exists()


def test_builds_whose_outputs_differ_fail_with_the_diff_and_no_zip(env, capsys):
    code, summary = _run(env, capsys, FakeUat(dll=lambda n: b"dll%d" % n))
    assert code == 1 and summary["ok"] is False and "differ" in summary["error"]
    assert json.loads((env.work / "compare.json").read_text("utf-8"))["differ"]
    assert not env.out.exists()


def test_another_toolchain_in_the_log_fails_the_build_before_anything_is_zipped(env, capsys):
    code, summary = _run(env, capsys, FakeUat(logs=(fakes.OTHER_MSVC_LINE,)))
    assert code == 1 and "msvc_tools" in summary["error"] and not env.out.exists()


def test_a_failed_build_and_a_failed_load_test_exit_1(env, capsys):
    assert _run(env, capsys, FakeUat(code=7))[0] == 1
    env.monkeypatch.setattr(tool.load_test, "run_load_test", lambda *a, **k: (False, "no report"))
    env.work = env.work.parent / "work2"
    code, summary = _run(env, capsys, FakeUat())
    assert code == 1 and "no report" in summary["error"] and not env.out.exists()


def test_a_build_that_wrote_into_the_repository_folder_fails_the_end_check(env, capsys):
    code, summary = _run(env, capsys, FakeUat(into_repo=True))
    assert code == 1 and "FilterPlugin.ini" in summary["error"]


@pytest.mark.parametrize("build", ["5.8.3-58902052", "5.9.0-1"])
def test_another_engine_build_is_refused_before_anything_runs(env, capsys, build):
    fakes.fake_engine(env.engine, build)
    fake_uat = FakeUat()
    code, summary = _run(env, capsys, fake_uat)
    assert code == 2 and not fake_uat.calls and not env.work.exists()


def test_a_platform_with_no_pin_is_refused(env, capsys):
    env.monkeypatch.setattr(tool.toolchains, "host_platform", lambda platform=None: "Mac")
    code, _summary = _run(env, capsys, FakeUat())
    assert code == 2


def test_build_environment_is_isolated_deterministic_and_scrubbed(tmp_path):
    profile = str(tmp_path / "profile")
    result = uat.build_env(profile, tmp_path / "uba", "Win64",
                           base_env={"SETHLANS_X": "1", "UE_ROOT": "x", "PATH": "p", "UnrealBuildTool_Other__x": "1"})
    assert result["UnrealBuildTool_BuildConfiguration__bDeterministic"] == "true"
    assert result["UBA_ROOT"] == str(tmp_path / "uba") and result["APPDATA"].startswith(profile)
    assert "SETHLANS_X" not in result and "UE_ROOT" not in result and "UnrealBuildTool_Other__x" not in result


def test_uat_command_is_a_list_without_a_shell_flag_set(tmp_path):
    argv = uat.uat_argv(tmp_path, "Win64", tmp_path / "p.uplugin", tmp_path / "out", fakes.WIN.uat_args)
    assert argv[0].endswith("RunUAT.bat") and argv[1:4] == ["BuildPlugin", f"-Plugin={tmp_path / 'p.uplugin'}",
                                                            f"-Package={tmp_path / 'out'}"]
    assert "-NoTargetPlatforms" in argv
