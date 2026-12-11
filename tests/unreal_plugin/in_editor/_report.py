# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The in-editor side's report writer, shared by ``check_facts.py``, ``check_child.py`` and ``check_guard.py``.

Imports no ``unreal`` (so the name extractor does not scan it) and only the standard library: it runs in Unreal's
Python 3.11. A report is a plain dict (no methods, so the name extractor finds no member to list). The
runner names three files in the environment:

- ``SETHLANS_EDITOR_TEST_SCRIPTS``: the folder the check scripts and this module were copied to;
- ``SETHLANS_EDITOR_TEST_PARAMS``: a JSON file with what the runner knows (paths, expected values);
- ``SETHLANS_EDITOR_TEST_WORK``: the runner's scratch folder (nothing may be written outside it);
- ``SETHLANS_EDITOR_TEST_REPORT``: where the report goes (UP-PL-3, UP-SND-1; test plan items 21-23)::

    {"test", "ok", "checks": [{"name", "ok", "detail"}], "evidence": {...}}

``evidence`` is what a run only records (raw engine texts for the spec); it is never judged. The report is written
atomically, and the runner judges only that file: the commandlet's exit code means nothing (it is non-zero when any
Python error is logged).
"""
import json
import os
import sys

PARAMS_ENV = "SETHLANS_EDITOR_TEST_PARAMS"
REPORT_ENV = "SETHLANS_EDITOR_TEST_REPORT"
SCRIPTS_ENV = "SETHLANS_EDITOR_TEST_SCRIPTS"
WORK_ENV = "SETHLANS_EDITOR_TEST_WORK"
DETAIL_MAX = 600


def load_params():
    with open(os.environ[PARAMS_ENV], encoding="utf-8") as handle:
        return json.load(handle)


def path_inside(path, parent):
    """Whether the real path of ``path`` lies strictly inside that of ``parent`` (compared by path parts)."""
    here, root = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(parent))
    try:
        return os.path.commonpath([here, root]) == root and here != root
    except ValueError:  # another drive
        return False


def _say(text):
    sys.stdout.write(f"{text}\n")  # reaches the editor log as a LogPython line


def new_report(test):
    return {"test": test, "ok": False, "checks": [], "evidence": {}}


def check(report, name, ok, detail=""):
    report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:DETAIL_MAX]})
    return bool(ok)


def record(report, key, value):
    report["evidence"][key] = value


def run(report, name, func, *args):
    """Run ``func(*args)``: it returns ``(ok, detail)``; an exception is a failed check named ``name``, never a crash."""
    try:
        ok, detail = func(*args)
    except Exception as exc:  # every failure is reported, none is raised
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    return check(report, name, ok, detail)


def all_ok(report):
    return bool(report["checks"]) and all(item["ok"] for item in report["checks"])


def write(report):
    """Atomic: a reader sees the old file or the whole new one."""
    path = os.environ[REPORT_ENV]
    report["ok"] = all_ok(report)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1, default=str)
    os.replace(tmp, path)


def finish(report):
    """Write the report and say so in the log (the runner reads the file, not the log)."""
    write(report)
    _say(f"editor test {report['test']}: {'ok' if report['ok'] else 'FAILED'}")
