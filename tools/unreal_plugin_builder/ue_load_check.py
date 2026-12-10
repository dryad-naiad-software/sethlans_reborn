# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs inside Unreal (``-run=pythonscript``): the built plugin loads and its module reports the build's digest.

Reads ``SETHLANS_LOAD_CHECK_DIGEST`` and ``SETHLANS_LOAD_CHECK_REPORT`` and always writes the report (UP-BLD-4)::

    {"ok", "stamp", "has_class", "imported", "errors"}

``imported``: ``import sethlans_unreal`` worked; ``stamp``: ``unreal.SethlansUnrealBuildInfo.get_build_stamp()``;
``ok``: all of them and the stamp equals the digest. Imports only ``json``, ``os``, ``sys`` and ``unreal``.
"""
import json
import os
import sys

import unreal


def check(digest):
    report = {"ok": False, "stamp": "", "has_class": False, "imported": False, "errors": []}
    try:
        import sethlans_unreal  # noqa: F401
        report["imported"] = True
    except Exception as exc:  # every failure is reported, none is raised
        report["errors"].append(f"import sethlans_unreal: {type(exc).__name__}: {exc}")
    report["has_class"] = hasattr(unreal, "SethlansUnrealBuildInfo")
    if report["has_class"]:
        try:
            report["stamp"] = str(unreal.SethlansUnrealBuildInfo.get_build_stamp())
        except Exception as exc:
            report["errors"].append(f"get_build_stamp: {type(exc).__name__}: {exc}")
    else:
        report["errors"].append("unreal.SethlansUnrealBuildInfo does not exist")
    report["ok"] = report["imported"] and report["has_class"] and report["stamp"] == digest
    return report


def main():
    report_path = os.environ["SETHLANS_LOAD_CHECK_REPORT"]
    try:
        report = check(os.environ["SETHLANS_LOAD_CHECK_DIGEST"])
    except Exception as exc:  # the report is written even when the check itself breaks
        report = {"ok": False, "stamp": "", "has_class": False, "imported": False,
                  "errors": [f"check failed: {type(exc).__name__}: {exc}"]}
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
    sys.stdout.write("sethlans load check: %s\n" % ("ok" if report["ok"] else "FAILED"))


main()
