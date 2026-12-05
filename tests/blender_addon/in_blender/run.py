# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Run the Blender add-on's tests in real Blender (spec tests 19-22a).

Usage, from the repository root::

    python tests/blender_addon/in_blender/run.py --blender <blender> [--blender <blender> ...] [--work <folder>]

For each Blender it builds the add-on zip (``shared.blender_addon_build``),
installs it with ``--command extension install-file`` into a scratch
``BLENDER_USER_RESOURCES``, builds the extras (``make_extras.py``), starts a
loopback HTTPS server, then runs each ``case_*.py`` with ``--background
--factory-startup --online-mode`` (``case_offline.py`` without
``--online-mode``).  Every Blender run gets scratch user
folders under ``--work`` (default ``temp/blender_addon_tests``); the home
folder holds Blender's user folder, so the add-on's store check accepts it.
It prints one line per case and a summary, and exits 1 when a case failed
or a script wrote no result, else 0.  Needs ``cryptography`` and
``urllib3`` (the loopback server of the integration tests).

The extras of tests 20 and 21 are not built on the GitHub-hosted macOS
runner with Blender 4.2, whose Blender segfaults while building them; those
cases are skipped there with that reason.
"""

import argparse
import json
import os
import platform
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shared.blender_addon_build import build_addon_zip  # noqa: E402
from tests.integration.blender_addon._addon_server import json_answer, serving  # noqa: E402
from tools.blender_addon_probe import blender_run as br  # noqa: E402
from tools.blender_addon_probe import steps  # noqa: E402
from tools.blender_addon_probe.run_probe import blender_version  # noqa: E402

ME_PATH = "/api/client-tokens/me/"
ME_ANSWER = {"token_id": 1, "name": "test computer", "username": "admin", "addon_version": "0.0.0"}
MACOS_VM_TEXT = ("the GitHub-hosted macOS runner's Blender 4.2 segfaults while building the extras; "
                 "the self-hosted Mac runs them")
TIMEOUT = 600


def extras_skip_reason(system, env, version):
    """The reason to leave the extras out, or ``''``: only the GitHub-hosted macOS runner with Blender 4.2."""
    hosted = env.get("GITHUB_ACTIONS") == "true" and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
    return MACOS_VM_TEXT if system == "Darwin" and hosted and version.startswith("4.2.") else ''


def case_env(scratch):
    """Scratch user folders (``blender_run.scratch_env``, no inherited Blender folder override) with Blender's
    user folder inside the home folder."""
    env = br.scratch_env(scratch)
    home = env["USERPROFILE" if os.name == "nt" else "HOME"]
    env["BLENDER_USER_RESOURCES"] = str(Path(home) / "blender_user")
    Path(env["BLENDER_USER_RESOURCES"]).mkdir(parents=True, exist_ok=True)
    return env


class Build:
    """One Blender build's work folder, environment and results."""

    def __init__(self, exe, work):
        self.exe = Path(exe)
        self.version = blender_version(self.exe, br.scratch_env(Path(work) / "version"))
        self.work = Path(work) / self.version
        if self.work.exists():
            shutil.rmtree(self.work)
        self.work.mkdir(parents=True)
        self.env = case_env(self.work / "scratch")
        self.results = []

    def blender(self, args, timeout=TIMEOUT):
        return br.run(self.exe, args, self.env, timeout=timeout)

    def record(self, name, status, detail=''):
        self.results.append({'name': name, 'status': status, 'detail': detail})

    def install(self):
        zip_path = self.work / "sethlans.zip"
        zip_path.write_bytes(build_addon_zip())
        run = self.blender(["--background", "--factory-startup", "--command", "extension", "install-file",
                            "-r", "user_default", "-e", zip_path])
        if run["exit"] != 0:
            raise SystemExit(f"Blender {self.version}: install failed\n{run['output'][-2000:]}")

    def extras(self, skip):
        """``<work>/extras/extras.blend`` built by ``make_extras.py``, or ``''`` when skipped."""
        if skip:
            return ''
        out = self.work / "extras.json"
        run = br.run_script(self.exe, str(HERE / "make_extras.py"), [str(self.work), str(out)], self.env,
                            timeout=TIMEOUT)
        built = br.read_json(out, run)
        failed = {k: v for k, v in built.get("built", {}).items() if v != "ok"}
        if "error" in built or failed:
            self.record("make_extras.py builds the extras", 'fail', json.dumps(built)[-1500:])
            return ''
        return str(self.work / "extras" / "extras.blend")

    def case(self, script, case_args, online=True):
        """Run one ``case_*.py`` (``--online-mode`` unless ``online`` is off); its cases join ``results``."""
        out = self.work / (script.replace(".py", ".json"))
        argv = ["--background", "--factory-startup", *(["--online-mode"] if online else []), "--python-exit-code",
                "3", "--python", HERE / script, "--", out, *case_args]
        run = self.blender(argv)
        found = br.read_json(out, run)
        if "cases" not in found:
            self.record(f"{script} wrote its result", 'fail', json.dumps(found)[-2000:])
            return
        self.results.extend(found["cases"])
        if run["exit"] != 0:
            self.record(f"{script} exits 0", 'fail', run["output"][-2000:])


def run_build(exe, work):
    build = Build(exe, work)
    print(f"Blender {build.version} ({exe})", flush=True)
    build.install()
    fixtures = steps.copy_fixtures(build.work / "fixtures")
    skip = extras_skip_reason(platform.system(), os.environ, build.version)
    extras = build.extras(skip)
    build.case("case_register.py", [])
    build.case("case_offline.py", [], online=False)
    build.case("case_facts.py", [fixtures, extras, skip])
    build.case("case_pack.py", [fixtures, extras, skip])
    build.case("case_zip.py", [fixtures, extras, skip])
    with serving(build.work, {ME_PATH: json_answer(200, ME_ANSWER)}) as server:
        build.case("case_tls.py", [server.url, server.fingerprint])
        reached = [r.path for r in server.requests]
    status = 'pass' if reached == [ME_PATH] else 'fail'
    build.record("BA-NET-4: only the pinned GET reached the server (nothing on a wrong pin)", status, str(reached))
    return build


def summary(builds):
    """Print every case and a total per build; ``True`` when nothing failed."""
    ok = True
    for build in builds:
        counts = {'pass': 0, 'fail': 0, 'skip': 0}
        for case in build.results:
            counts[case['status']] += 1
            print(f"  [{case['status']:4}] {build.version}: {case['name']}")
            if case['status'] != 'pass' and case['detail']:
                print("         " + case['detail'].strip().replace("\n", "\n         "))
        print(f"Blender {build.version}: {counts['pass']} passed, {counts['fail']} failed, {counts['skip']} skipped")
        ok = ok and counts['fail'] == 0 and counts['pass'] > 0
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--blender", action="append", required=True, help="a Blender executable (repeatable)")
    parser.add_argument("--work", default=str(ROOT / "temp" / "blender_addon_tests"), help="scratch folder")
    args = parser.parse_args(argv)
    work = Path(os.path.abspath(args.work))
    builds = [run_build(os.path.abspath(exe), work) for exe in args.blender]
    return 0 if summary(builds) else 1


if __name__ == "__main__":
    sys.exit(main())
