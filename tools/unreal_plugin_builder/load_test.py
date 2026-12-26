# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The load test (UP-BLD-4): the built plugin in a throwaway project, opened by the editor commandlet, which writes a
report; success is judged by the report, never by the exit code (the commandlet exits non-zero on any logged
Python error)."""
import json
import shutil
import socket
import sys
from pathlib import Path

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.unreal_executor import farm_defaults, user_state, zen_private

from tools.unreal_plugin_builder import procs
from tools.unreal_plugin_builder.errors import BuildFailed

LOAD_TIMEOUT_SECONDS = 600
ZEN_PORTS = range(8700, 8710)
UE_DEFAULT_ZEN_PORT = 8558
CHECK_SCRIPT = Path(__file__).with_name("ue_load_check.py")
UPROJECT = {"FileVersion": 3, "EngineAssociation": "", "Category": "", "Description": "Sethlans plugin load test"}
EDITORS = {"Win64": "Win64/UnrealEditor-Cmd.exe", "Linux": "Linux/UnrealEditor", "Mac": "Mac/UnrealEditor-Cmd"}


def _listening(port) -> bool:
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def worker_zen_ports(zen_port=None) -> range:
    """The ports of the worker's configured Zen slots: Zen's auto-launch shuts down a zenserver on its port that has
    another data folder, which could be a worker's."""
    start = config_unreal.load()["ZEN_PORT"] if zen_port is None else zen_port
    return range(start, start + config_unreal.ZEN_PORT_SLOTS)


def free_port(ports=ZEN_PORTS, listening=_listening, zen_port=None) -> int:
    """The first of ``ports`` with nothing listening on 127.0.0.1, never 8558 and never a worker Zen slot's port."""
    avoid = worker_zen_ports(zen_port)
    for port in ports:
        if port != UE_DEFAULT_ZEN_PORT and port not in avoid and not listening(port):
            return port
    raise BuildFailed(f"no free port in {ports.start}-{ports.stop - 1} for the load test's Zen")


def write_project(folder) -> Path:
    """``<folder>/LoadTest/LoadTest.uproject`` with no content."""
    project = Path(folder) / "LoadTest"
    project.mkdir(parents=True)
    path = project / "LoadTest.uproject"
    path.write_text(json.dumps(UPROJECT, indent=1) + "\n", encoding="utf-8")
    return path


def install_plugin(out, uproject, debug_suffixes) -> Path:
    """Copy the build output into the project's ``Plugins/SethlansUnreal`` without ``HostProject/`` or debug files."""
    suffixes = tuple(s.casefold() for s in debug_suffixes)
    dest = Path(uproject).parent / "Plugins" / "SethlansUnreal"
    shutil.copytree(out, dest, ignore=lambda folder, names: [
        n for n in names if (Path(folder) == Path(out) and n == "HostProject") or n.casefold().endswith(suffixes)])
    return dest


def editor_argv(engine_root, platform, uproject, script, abslog, cache_dir, port) -> list:
    return [str(Path(engine_root) / "Engine" / "Binaries" / EDITORS[platform]), str(uproject), "-run=pythonscript",
            f"-script={script}", "-unattended", "-nosplash", "-nullrhi", "-log", f"-abslog={abslog}",
            *farm_defaults.NETWORK_FLAGS, *farm_defaults.CRASH_REPORT_FLAGS,
            *zen_private.zen_flags(str(cache_dir), port), *user_state.isolation_args()]


def judge(report_path, digest):
    """``(passed, why)``: only a report with ``ok`` true and the same digest as the stamp passes."""
    try:
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "the load test wrote no readable report"
    if report.get("ok") is not True:
        return False, f"the load check failed: {report.get('errors')}"
    if report.get("stamp") != digest:
        return False, f"the plugin reports the stamp {report.get('stamp')!r}, not {digest}"
    return True, ""


def run_load_test(engine_root, platform, out, work, cache_dir, digest, env, debug_suffixes):
    """Run the test under ``<work>/loadtest``; returns ``(passed, why)``. The exit code is logged, not judged."""
    procs.refuse_if_running(error=BuildFailed)  # nothing may have started since the builds
    folder = Path(work) / "loadtest"
    folder.mkdir()
    uproject = write_project(folder)
    install_plugin(out, uproject, debug_suffixes)
    script = folder / CHECK_SCRIPT.name
    shutil.copyfile(CHECK_SCRIPT, script)
    report = folder / "report.json"
    Path(cache_dir).mkdir(parents=True, exist_ok=True)  # ensure_zen_dirs does not make the parent
    zen_private.ensure_zen_dirs(str(cache_dir))
    argv = editor_argv(engine_root, platform, uproject, script, folder / "editor.log", cache_dir, free_port())
    run_env = dict(env, SETHLANS_LOAD_CHECK_DIGEST=digest, SETHLANS_LOAD_CHECK_REPORT=str(report))
    result = procs.run_logged(argv, run_env, work, folder / "stdout.log", LOAD_TIMEOUT_SECONDS, work)
    if result.killed:
        print(f"killed leftover processes after the load test: {list(result.killed)}", file=sys.stderr)
    if result.timed_out:
        return False, f"the load test did not finish in {LOAD_TIMEOUT_SECONDS} s {list(result.reasons)}"
    passed, why = judge(report, digest)
    return passed, why or f"exit code {result.code}"
