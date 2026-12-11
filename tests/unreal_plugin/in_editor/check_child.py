# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test 22 (UP-SND-1, UP-SND-3, UP-NET-2): the background process, started from the editor's Python. Uses no
``unreal`` name itself (the glue it calls does), so the name extractor has nothing to scan here.

``mode`` ``scan`` (params): the editor's own Python is found; a ``scan`` of the throwaway project is started with
``child_proc.start`` and driven with ``tick.Driver.step`` (post-tick callbacks do not run in a commandlet) until the
final status; its findings hold the N3 note for the folders left out; the per-user folder, its store and ``outbox/``
are in the redirected profile; the request line's size and the time ``start`` took are recorded (the pipe note).

``mode`` ``exit``: a ``refresh`` against the runner's loopback TLS listener, which never answers. The report is
written as soon as the child runs, with its PID and work folder; the runner then kills only the editor and checks
that the child ends ``cancelled`` (end-of-file on its stdin). If the runner does not come, this script ends the
action itself after ``EXIT_WAIT`` seconds.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.environ["SETHLANS_EDITOR_TEST_SCRIPTS"])
from _engine_evidence import engine_python_evidence  # noqa: E402
from _report import WORK_ENV, check, finish, load_params, new_report, path_inside, record, run, write  # noqa: E402
from sethlans_unreal.core import child_proc as cp  # noqa: E402
from sethlans_unreal.core.child_proc import cancel, engine_python, start  # noqa: E402
from sethlans_unreal.core.paths import check_folder, ensure_folder, user_folder  # noqa: E402
from sethlans_unreal.core.settings import Settings, load_settings, save_connection, save_settings  # noqa: E402
from sethlans_unreal.core.store import Connection  # noqa: E402
from sethlans_unreal.glue.editor_facts import project_dir  # noqa: E402
from sethlans_unreal.glue.tick import Driver  # noqa: E402

import sethlans_unreal  # noqa: E402

FINAL_TIMEOUT = 240.0
EXIT_WAIT = 120.0
TOKEN = "sbt_" + "a" * 40


def plugin_python_dir():
    return os.path.dirname(os.path.dirname(os.path.abspath(sethlans_unreal.__file__)))


def wait_child(timeout):
    """Wait for the registry's process (``wait(timeout)``, never a sleep loop); ``True`` when there is none left."""
    entry = vars(cp)["_registry"]
    if entry is None:
        return True
    try:
        vars(entry)["proc"].wait(timeout)
    except Exception:  # still running after ``timeout`` (subprocess.TimeoutExpired)
        return False
    return True


def check_python():
    path = engine_python(sys.base_prefix)
    return os.path.isfile(path), path


def check_in_work(folder):
    """The plugin's per-user folder, as this editor resolves it, must lie inside the runner's scratch folder."""
    work = os.environ[WORK_ENV]
    return path_inside(folder, work), f"per-user folder {folder}, scratch folder {work}"


def drive(request, folder):
    """Start ``request`` and step the driver to its final status; ``(final status, start seconds, request bytes)``."""
    done = []
    driver = Driver(lambda status: None, done.append)
    began = time.monotonic()
    start(request, plugin_python_dir(), folder)
    took = time.monotonic() - began
    end = time.monotonic() + FINAL_TIMEOUT
    while not done and time.monotonic() < end:
        driver.step(time.monotonic())
        wait_child(0.25)
    if not done:
        cancel()
        raise RuntimeError(f"no final status in {FINAL_TIMEOUT} s")
    return done[0], took, len(json.dumps(request).encode("utf-8")) + 1


def check_scan(report, params, folder, project):
    save_settings(folder, project, Settings(share_folder=params["share"]))
    share = load_settings(folder, project).share_folder
    request = {"action": "scan", "project_dir": project, "store_folder": folder,
               "values": {"archive_mode": "zip", "share_folder": share, "plugin_roots": []}}
    status, took, size = drive(request, folder)
    record(report, "scan", {"state": status["state"], "request_bytes": size, "start_seconds": round(took, 3),
                            "result": status["result"], "findings": status["findings"], "error": status["error"]})
    record(report, "engine_python", engine_python_evidence())
    notes = [item for item in status["findings"] if item[1] == "UP-PF-N3" and item[3]]
    outbox = os.path.join(folder, "outbox")
    left = os.listdir(outbox) if os.path.isdir(outbox) else None
    check(report, "the scan ended done", status["state"] == "done", status["error"] or status["state"])
    check(report, "findings hold the N3 note", bool(notes), f"findings: {status['findings']}")
    check(report, "the work folder is gone", left == [], f"outbox holds {left}")
    return True, ""


def start_exit_child(report, params, folder, project):
    save_connection(folder, project, Connection(params["manager_url"], params["fingerprint"], TOKEN, 1, "test", "test"))
    start({"action": "refresh", "project_dir": project, "store_folder": folder, "values": {}}, plugin_python_dir(),
          folder)
    entry = vars(cp)["_registry"]
    record(report, "child", {"pid": vars(vars(entry)["proc"])["pid"], "work": vars(entry)["work"]})
    check(report, "the child runs", cp.is_running(), "")
    write(report)  # the runner reads the child's PID and work folder from this file, then kills the editor only
    return True, ""


def finish_exit(report):
    """The runner did not come: end the action ourselves (the report already holds what the runner needed)."""
    if not wait_child(EXIT_WAIT):
        cancel()
        wait_child(30.0)
    finish(report)


def main():
    params = load_params()
    report = new_report(22)
    folder, project = user_folder(), project_dir()
    run(report, "the editor's own Python exists", check_python)
    if not run(report, "the per-user folder is inside the scratch folder", check_in_work, folder):
        finish(report)  # nothing is written before this passes
        return
    ensure_folder(folder)
    check_folder(folder, project)
    if params["mode"] == "scan":
        run(report, "scan ran", check_scan, report, params, folder, project)
        finish(report)
    else:
        run(report, "refresh child started", start_exit_child, report, params, folder, project)
        finish_exit(report)


main()  # the commandlet runs the file; it is never imported
