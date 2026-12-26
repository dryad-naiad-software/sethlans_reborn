# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""One isolated editor run and the judging of its report (host side, no Unreal import).

Everything here reuses the build tool's guards: ``procs.refuse_if_running`` before a launch, ``procs.run_logged``
with a timeout and ``kill_ours`` after, the farm profile and Zen flags of ``load_test.editor_argv``. The runner never
judges an exit code (the commandlet exits non-zero when any Python error is logged): only the report file.
"""
import dataclasses
import json
import sys
import time
from pathlib import Path

import psutil
from sethlans_worker_agent.unreal_executor import farm_defaults, user_state, zen_private

from tools.unreal_plugin_builder import load_test, procs
from tools.unreal_plugin_builder.errors import BuildFailed

CLEAR_SECONDS = 30
POLL_SECONDS = 0.5
SCRIPTS_ENV, PARAMS_ENV, REPORT_ENV, WORK_ENV = ("SETHLANS_EDITOR_TEST_SCRIPTS", "SETHLANS_EDITOR_TEST_PARAMS",
                                                 "SETHLANS_EDITOR_TEST_REPORT", "SETHLANS_EDITOR_TEST_WORK")


@dataclasses.dataclass(frozen=True)
class Session:
    """What every run shares: the engine, the work folder, the farm profile and the isolated environment."""

    root: str
    platform: str
    work: Path
    cache_dir: Path
    profile: str
    env: dict
    uproject: Path
    scripts: Path


@dataclasses.dataclass(frozen=True)
class Run:
    report: Path
    log: Path
    stdout: Path
    result: object  # a ``procs.RunResult``


def wait_for(done, timeout, sleep=time.sleep, clock=time.monotonic, interval=POLL_SECONDS) -> bool:
    """``True`` as soon as ``done()`` is; ``False`` after ``timeout`` seconds."""
    end = clock() + timeout
    while not done():
        if clock() >= end:
            return False
        sleep(interval)
    return True


def unreal_running(iterate=psutil.process_iter) -> bool:
    return any(procs.is_unreal_process(p) for p in iterate(["pid", "name", "cmdline"]))


def before_launch(sleep=time.sleep, clock=time.monotonic, iterate=psutil.process_iter) -> None:
    """Wait for the Zen server killed after the last run to exit, then refuse while anything Unreal runs."""
    wait_for(lambda: not unreal_running(iterate), CLEAR_SECONDS, sleep, clock)
    procs.refuse_if_running(iterate, error=BuildFailed)


def commandlet_argv(s: Session, script, abslog, port) -> list:
    """The load test's argv: ``-run=pythonscript -script=<script>``, ``-nullrhi``, network, Zen and isolation flags."""
    return load_test.editor_argv(s.root, s.platform, s.uproject, script, abslog, s.cache_dir, port)


def game_argv(s: Session, script, abslog, port) -> list:
    """``-game -nullrhi`` with the script as ``-ExecCmds="py <script>,quit"`` (queued in ``-game`` too; the Python
    commandlet switches do not run outside the editor commandlet; the worker's warm-up carries the same token)."""
    return [str(Path(s.root) / "Engine" / "Binaries" / load_test.EDITORS[s.platform]), str(s.uproject), "-game",
            "-nullrhi", "-unattended", "-nosplash", "-log", f"-abslog={abslog}", f"-ExecCmds=py {script},quit",
            *farm_defaults.NETWORK_FLAGS, *farm_defaults.CRASH_REPORT_FLAGS, *zen_private.zen_flags(str(s.cache_dir), port),
            *user_state.isolation_args()]


def run_env(s: Session, folder, params, params_name=PARAMS_ENV) -> tuple:
    """``(env, report path)``: the isolated environment plus the ``SETHLANS_EDITOR_TEST_*`` names; ``params_name``
    is the variable that names the params file (the fixture's script reads another one)."""
    report, params_path = folder / "report.json", folder / "params.json"
    params_path.write_text(json.dumps(params, indent=1), encoding="utf-8")
    names = {SCRIPTS_ENV: str(s.scripts), params_name: str(params_path), REPORT_ENV: str(report), WORK_ENV: str(s.work)}
    env = dict(s.env, **names)
    return env, report


def run_check(s: Session, name, script, params, timeout, game=False, params_name=PARAMS_ENV) -> Run:
    """Run ``<scripts>/<script>`` in an editor under ``<work>/runs/<name>``; the exit code is logged, not judged."""
    folder = s.work / "runs" / name
    folder.mkdir(parents=True)
    env, report = run_env(s, folder, params, params_name)
    port, abslog = load_test.free_port(), folder / "editor.log"
    build = game_argv if game else commandlet_argv
    argv = build(s, s.scripts / script, abslog, port)
    before_launch()
    result = procs.run_logged(argv, env, s.work, folder / "stdout.log", timeout, s.work)
    if result.killed:
        print(f"killed leftover processes after {name}: {list(result.killed)}", file=sys.stderr)
    return Run(report, abslog, folder / "stdout.log", result)


def judge(report_path, test) -> tuple:
    """``(passed, why)``: only a readable report for ``test`` with ``ok`` true and every check ok passes (``test`` is
    ``None`` for the fixture's own report, which lists ``errors`` instead of checks)."""
    try:
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "the run wrote no readable report"
    if not isinstance(report, dict) or (test is not None and report.get("test") != test):
        return False, f"the report is not for test {test}"
    checks = report.get("checks")
    failing = [c for c in checks if not (isinstance(c, dict) and c.get("ok") is True)] if isinstance(checks, list) else []
    if test is not None and not checks:
        return False, "the report holds no checks"
    if report.get("ok") is not True or failing:
        shown = [f"{c.get('name')}: {c.get('detail')}" if isinstance(c, dict) else repr(c) for c in failing]
        errors = report.get("errors")
        listed = [str(e) for e in errors] if isinstance(errors, list) else []
        return False, "; ".join(shown or listed or ["the report says not ok"])
    return True, ""


def log_text(*paths) -> str:
    """The text of the log files given (the editor log, the captured output); a missing one is skipped."""
    parts = []
    for path in paths:
        try:
            parts.append(Path(path).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return "\n".join(parts)


def sethlans_log_line(text) -> str:
    """The first ``LogPython`` line that has ``Sethlans:`` (the plugin's own log prefix), or an empty string."""
    for line in text.splitlines():
        if "LogPython" in line and "Sethlans:" in line:
            return line.strip()
    return ""
