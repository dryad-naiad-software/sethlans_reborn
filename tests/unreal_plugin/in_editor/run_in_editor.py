# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the plugin's real-editor tests 21, 22 and 23 (UP-PL-3, UP-SND-1..5, UP-PF-1, UP-CPP-3, UP-NET-2, UP-MW-1).

    python tests/unreal_plugin/in_editor/run_in_editor.py --engine-root <UE_5.8 folder> --build-zip <zip> \\
        --work <new scratch folder> [--tests 21,22,23] [--watch <folder>]

``--build-zip`` is a build zip of ``tools/build_unreal_plugin.py`` for this machine's platform, made from the
checked-out source (a stale one is refused). It is assembled into the shipped plugin zip exactly as the manager does
and extracted into the throwaway project's ``Plugins/``. The editor runs are the build tool's load test again, with
nothing new in the isolation: ``-nullrhi`` (no GPU), the farm profile and a private Zen under ``--work``, the Zen
registry key exported and the watched folders listed before and after (any change outside ``--work`` fails the
run), and ``procs.refuse_if_running`` before each launch. One line per test: ``test 21: passed`` or ``test 21:
failed: <why>``; exit 0 only when every chosen test passed. Reports, logs and the plugin's evidence stay in
``<work>/runs``.
"""
import argparse
import importlib
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
for _path in (str(HERE), str(REPO / "worker"), str(REPO)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from sethlans_worker_agent import env_cleanup  # noqa: E402
from sethlans_worker_agent.unreal_executor import user_state, zen_private  # noqa: E402

from _report import path_inside  # noqa: E402
import editor_exit  # noqa: E402
import editor_farm  # noqa: E402
import editor_install  # noqa: E402
import editor_runs as runs  # noqa: E402
from make_uproject import write_uproject  # noqa: E402
from shared.unreal_plugin_digest import source_digest  # noqa: E402
from tools import build_unreal_plugin as build_tool  # noqa: E402
from tools.unreal_plugin_builder import procs, scratch, toolchains, watch  # noqa: E402
from tools.unreal_plugin_builder.errors import BuildFailed, BuildRefused  # noqa: E402

TESTS = (21, 22, 23)
FIXTURE_TIMEOUT, CHECK_TIMEOUT = 600, 300
SCRIPT_NAMES = ("_engine_evidence.py", "_report.py", "check_facts.py", "check_child.py", "check_guard.py", "make_project.py")
FACTS_SCRIPT = REPO / "worker" / "sethlans_worker_agent" / "unreal_executor" / "ue_scripts" / "sethlans_preset_facts.py"
FIXTURE_PARAMS_ENV = "SETHLANS_UNREAL_FIXTURE_PARAMS"
CONTENT_ROOT = "/Game/SethlansFixture"


def parse_tests(text) -> tuple:
    try:
        chosen = tuple(sorted({int(part) for part in text.split(",")}))
    except ValueError:
        raise BuildRefused(f"--tests {text!r} is not a comma list of test numbers") from None
    if not chosen or not set(chosen) <= set(TESTS):
        raise BuildRefused(f"--tests {text!r} must name tests from {list(TESTS)}")
    return chosen


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--engine-root", help=f"the engine install (default: ${build_tool.ENGINE_ROOT_ENV})")
    parser.add_argument("--build-zip", required=True, help="a build zip of tools/build_unreal_plugin.py")
    parser.add_argument("--work", required=True, help="scratch folder: new or empty, no whitespace; kept")
    parser.add_argument("--tests", default="21,22,23", help="test numbers to run (default: %(default)s)")
    parser.add_argument("--watch", action="append", default=[], help="a folder to add to the write check")
    return parser.parse_args(argv)


def checked_work(work, root) -> Path:
    """The scratch folder as the build tool checks it (also: not inside any ``Unreal Projects`` folder)."""
    return scratch.check_work_dir(work, root, build_tool.PLUGIN_ROOT)


def isolated_env(profile) -> dict:
    """The worker's scrubbed Unreal environment with the per-user folders redirected to the farm profile."""
    env = env_cleanup.clean_env_for_unreal(None)
    env.update(user_state.isolation_env(profile))
    user_state.check_isolated_env(env, profile)
    return env


def prepare(opts, environ=os.environ) -> tuple:
    """Every check that can refuse, then the work folder and the farm profile; ``(session, facts for the checks)``."""
    root = opts.engine_root or environ.get(build_tool.ENGINE_ROOT_ENV)
    if not root:
        raise BuildRefused(f"no engine: pass --engine-root or set {build_tool.ENGINE_ROOT_ENV}")
    platform = toolchains.host_platform()
    digest = source_digest(build_tool.PLUGIN_DIR)
    data, info = editor_install.read_build_zip(opts.build_zip, platform, digest)
    pin = toolchains.pinned(toolchains.load(build_tool.TOOLCHAINS), info["engine_series"], platform)
    engine_build = toolchains.check_engine(root, info["engine_series"], pin)
    work = checked_work(opts.work, root)
    procs.refuse_if_running()
    cache_dir = work / "cache"
    cache_dir.mkdir(parents=True)
    try:
        profile = user_state.profile_dir(str(cache_dir))
        user_state.ensure_profile(profile)
        folders = user_state.check_known_folders(profile)
        if not folders.ok:
            raise BuildRefused(f"known-folder check failed: {folders.reason}")
        env = isolated_env(profile)
    except (OSError, user_state.IsolationError) as exc:
        raise BuildRefused(f"cannot make the farm profile safely: {exc}") from exc
    zen_private.ensure_zen_dirs(str(cache_dir))
    session = runs.Session(str(root), platform, work, cache_dir, profile, env, work / "project" / "SethlansFixture.uproject",
                           work / "scripts")
    return session, {"data": data, "info": info, "engine_build": engine_build, "digest": digest}


def set_up(s: runs.Session, facts) -> dict:
    """The throwaway project with the shipped plugin installed, the scripts copied, and the fixture made."""
    write_uproject(s.uproject.parent, s.uproject.stem, engine_association="")
    editor_install.extract(editor_install.plugin_zip(facts["data"], facts["info"], s.platform), s.uproject.parent)
    s.scripts.mkdir()
    for name in SCRIPT_NAMES:
        shutil.copyfile(HERE / name, s.scripts / name)
    fixture = runs.run_check(s, "fixture", "make_project.py", {"report_path": str(s.work / "runs" / "fixture" / "report.json"),
                                                               "content_root": CONTENT_ROOT},
                             FIXTURE_TIMEOUT, params_name=FIXTURE_PARAMS_ENV)
    passed, why = runs.judge(fixture.report, None)
    if fixture.result.timed_out or not passed:
        raise BuildFailed(f"the fixture was not made: {why or 'it did not finish in time'}")
    return json.loads(fixture.report.read_text(encoding="utf-8"))


def judged(run, test) -> tuple:
    if run.result.timed_out:
        return False, f"the editor did not finish in {CHECK_TIMEOUT} s"
    return runs.judge(run.report, test)


def test_21(s, facts, fixture) -> tuple:
    params = {"fixture_report": str(s.work / "runs" / "fixture" / "report.json"), "facts_script": str(FACTS_SCRIPT),
              "engine_build": facts["engine_build"], "digest": facts["digest"], "project_file": str(s.uproject)}
    return judged(runs.run_check(s, "t21", "check_facts.py", params, CHECK_TIMEOUT), 21)


def test_22(s, facts, fixture) -> tuple:
    share = s.work / "share"
    share.mkdir()
    params = {"profile": s.profile, "share": str(share)}
    passed, why = judged(runs.run_check(s, "t22-scan", "check_child.py", dict(params, mode="scan"), CHECK_TIMEOUT), 22)
    if not passed:
        return False, f"scan: {why}"
    passed, why = editor_exit.run_exit(s, params)
    return (True, "") if passed else (False, f"editor exit: {why}")


def plugin_folder(s) -> Path:
    """The plugin's per-user folder as the plugin itself resolves it in the isolated environment."""
    python_dir = str(s.uproject.parent / "Plugins" / "SethlansUnreal" / "Content" / "Python")
    if python_dir not in sys.path:
        sys.path.insert(0, python_dir)  # the installed copy: its shared modules are only there after the assembly
    paths = importlib.import_module("sethlans_unreal.core.paths")
    return Path(paths.user_folder(environ=s.env, system=sys.platform, home=s.env.get("HOME")))


def remove_inside_work(s, folder):
    """Delete ``folder`` only when it lies strictly inside the work folder: never rely on the redirect alone."""
    if not path_inside(folder, s.work):
        raise BuildFailed(f"refusing to delete {folder}: it is not inside the work folder")
    shutil.rmtree(folder, ignore_errors=True)


def test_23(s, facts, fixture) -> tuple:
    remove_inside_work(s, plugin_folder(s).parent)  # test 22's; what appears now is the plugin's
    for mode in ("commandlet", "game"):
        run = runs.run_check(s, f"t23-{mode}", "check_guard.py", {"mode": mode}, CHECK_TIMEOUT, game=mode == "game")
        passed, why = judged(run, 23)
        line = runs.sethlans_log_line(runs.log_text(run.log, run.stdout))
        if not passed or line or plugin_folder(s).exists():
            return False, f"{mode}: {why or line or f'{plugin_folder(s)} exists in the profile'}"
    passed, why = editor_farm.run_farm(s, fixture)
    return (True, why) if passed else (False, f"farm launch: {why}")  # a skipped farm part keeps its note


def result_line(n, passed, why) -> str:
    """One line per test; a pass that carries a note (a part that did not run) is never a plain ``passed``."""
    if not passed:
        return f"test {n}: failed: {why}"
    return f"test {n}: passed, but not everything ran ({why})" if why else f"test {n}: passed"


def run_tests(s, facts, chosen) -> dict:
    """``{test: (passed, why)}``; a setup failure fails every chosen test with its reason."""
    try:
        fixture = set_up(s, facts)
    except (BuildFailed, BuildRefused, OSError, ValueError) as exc:
        return {n: (False, str(exc)) for n in chosen}
    found, table = {}, {21: test_21, 22: test_22, 23: test_23}
    for n in chosen:
        try:
            found[n] = table[n](s, facts, fixture)
        except Exception as exc:  # one broken test must not hide the others' results
            traceback.print_exc()
            found[n] = (False, f"{type(exc).__name__}: {exc}")
    return found


def run(opts) -> int:
    chosen = parse_tests(opts.tests)
    s, facts = prepare(opts)
    guard = watch.Watch(s.platform, s.root, s.work, opts.watch)
    guard.start()
    try:
        results = run_tests(s, facts, chosen)
    finally:
        procs.kill_ours(s.work)  # nothing of this run may outlive it, even when it was aborted
        try:
            forbidden = guard.finish()  # always, whatever failed
        except BuildFailed as exc:
            forbidden = [str(exc)]
    for n, (passed, why) in sorted(results.items()):
        print(result_line(n, passed, why))
    if forbidden:
        print(f"the run wrote outside its scratch folder: {forbidden}", file=sys.stderr)
    print(f"reports and logs: {s.work / 'runs'}")
    return 0 if all(p for p, _ in results.values()) and not forbidden else 1


def main(argv=None) -> int:
    started = time.monotonic()
    try:
        code = run(parse_args(argv))
    except BuildRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        code = 2
    except BuildFailed as exc:
        print(f"failed: {exc}", file=sys.stderr)
        code = 1
    print(f"{round(time.monotonic() - started, 1)} s")
    return code


if __name__ == "__main__":
    sys.exit(main())
