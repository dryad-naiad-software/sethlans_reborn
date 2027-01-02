# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Build-time install smoke: the frozen launcher's unattended setup through to RUNNING.

Runs the built launcher (``--launcher-dir``, default ``<bin-root>/launcher``;
on macOS ``Sethlans.app/Contents/MacOS``) and ``run_manager`` from
``--bin-root`` against a fresh scratch folder. The launcher gets no
``SETHLANS_SETTINGS_DIR``: its per-user folders point into the scratch
folder, so it finds its settings folder the installed way, and the
answers file names that folder as the data folder, as setup pre-fills it
(``_install_smoke_files``). The real per-user Sethlans folders are never
touched; every port is a free one.

1. ``run_manager --hash-password`` hashes the admin password (FR-UA-2);
   the answers file (``manager_worker``, SQLite, the admin by hash, the
   worker page password from a ``*_file``) and the secret file are
   owner-only in owner-only folders (FR-UA-1, -3).
2. ``<launcher> --setup-file <answers> --setup-result <file> --no-browser``,
   no ``--setup-only`` (FR-UA-5, -8, FR-IN-4): the result file says saved;
   the launcher reaches ``RUNNING`` on the chosen port with the worker up;
   ``/api/health/`` answers ``mode: normal`` over HTTPS through Caddy and
   the worker page's health answers; the admin logs in
   (``POST /api/auth/login/``); the API documentation, the API schema and
   a refused CSRF check answer their pages, not 500 (#724); setting up a
   phone code answers its picture, and nothing is turned on; the manager
   uses the FFmpeg of its own bundle, downloaded none, and that program
   makes every video preset (#835);
   ``logs/unattended-setup.log`` reports the
   save; ``setup/answers_used`` lists the file's SHA-256 (FR-UA-6); the
   answers file is unchanged (FR-UA-4); setup is finished with no
   ``[first_admin]`` left; no old setup file or setup token (AC-7).
   After the stop, neither plain password is in any other file (AC-5).
3. The same command again: the result says skipped, the log says nothing
   was applied, setup stays finished with the same ``completed_at``, and
   the launcher goes on to ``RUNNING`` with a new manager (FR-UA-6, -8).

Each start is ended through its own process tree (``ProcessTree``: the
PIDs this tool started and what they started, never by name). A 900 s
watchdog bounds the whole run. On any failure the logs are printed with
the passwords redacted.

Usage: python tools/install_smoke.py --bin-root DIR [--launcher-dir DIR] [--manager-port N]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import secrets
import shutil
import sys
import tempfile
import threading
import traceback

_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))

from _install_smoke_checks import (  # noqa: E402
    ADMIN_PAGES, PAGES, finished_problems, health_problems, leak_problems, log_problems, login_problems,
    old_file_problems, page_problems, read_log_from, read_result, read_state, state_problems, unchanged_problems,
)
from _install_smoke_ffmpeg import AdminSession, check_running_manager  # noqa: E402
from _install_smoke_files import (  # noqa: E402
    MODE, WORKER_UI_PORT_ENV, answers_text, launcher_cmd, launcher_env, make_scratch, pick_ports, settings_folder,
)
from _install_smoke_run import LauncherRun, stop_all  # noqa: E402
from _install_smoke_second_step import check_second_step  # noqa: E402
from _setup_smoke_answers import hash_problems, result_problems, used_problems, write_owner_only  # noqa: E402
from _setup_smoke_checks import ADMIN_USERNAME, smoke_parent  # noqa: E402
from _setup_smoke_proc import ChildTracker, SmokeFailure  # noqa: E402
from _smoke_common import (  # noqa: E402
    dump_logs, err, http_call, http_get_json, install_wall_clock_watchdog, login_call, redact_text,
)
from check_bundled_ffmpeg import bundled_program  # noqa: E402
from setup_smoke import component_cmd  # noqa: E402

WALL_CLOCK_SECONDS = 900
HASH_SECONDS = 60
RESULT_SECONDS = 300  # more than the launcher's own 240 s bound on the setup child
RUNNING_SECONDS = 300  # a cold manager start (migrate, collectstatic), then the worker
LOG_NAME = "unattended-setup.log"


def _fail_on(problems: list[str], step: str) -> None:
    if problems:
        raise SmokeFailure(f"{step}: " + "; ".join(problems))


class InstallSmoke:
    """One run: its scratch folder, environment, answers and launcher starts."""

    def __init__(self, bin_root: pathlib.Path, launcher_dir: pathlib.Path, manager_port: int):
        self.manager = component_cmd(bin_root, "manager")
        self.ffmpeg = bundled_program(bin_root / "manager")
        self.launcher = launcher_cmd(launcher_dir, sys.platform)
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="sethlans-install-smoke-",
                                                  dir=smoke_parent(os.environ, sys.platform)))
        make_scratch(self.root)
        self.settings = settings_folder(self.root, sys.platform)
        self.port, ports = pick_ports(manager_port)
        self.base_url = f"https://127.0.0.1:{self.port}"
        self.worker_url = f"https://127.0.0.1:{ports[WORKER_UI_PORT_ENV]}"
        self.env = launcher_env(os.environ, self.root, ports)
        self.hashing = ChildTracker(dict(self.env, SETHLANS_SETTINGS_DIR=str(self.root / "hash-settings")))
        self.password = "Smoke-" + secrets.token_urlsafe(24)
        self.ui_password = "Smoke-ui-" + secrets.token_urlsafe(24)
        self.answers = self.ui_file = None
        self.sha256 = ""
        self.runs: list[LauncherRun] = []
        self._dumped = threading.Lock()

    @property
    def secrets(self) -> list[str]:
        return [self.password, self.ui_password]

    def write_answers(self) -> None:
        """Step 1 (the hash in a settings folder of its own, so the launcher's is still new)."""
        code, out, errs = self.hashing.run(self.manager + ["--hash-password"], (self.password + "\n").encode(),
                                           HASH_SECONDS)
        password_hash, problems = hash_problems(code, out)
        if self.password.encode() in out + errs:
            problems.append("the plain admin password is in the output")
        _fail_on(problems, "--hash-password")
        self.ui_file = write_owner_only(self.root / "secrets", "ui-password.txt", self.ui_password + "\n")
        self.answers = write_owner_only(self.root / "answers", "answers.ini",
                                        answers_text(self.settings, self.port, password_hash, self.ui_file))
        self.sha256 = hashlib.sha256(self.answers.read_bytes()).hexdigest()
        print(f"Step 1 passed: hashed by run_manager; owner-only answers file {self.answers}")

    def start(self, number: int, *, skipped: bool) -> LauncherRun:
        """Start the launcher with the answers file; wait for its setup result."""
        result = self.root / f"result-{number}.json"
        argv = self.launcher + ["--setup-file", str(self.answers), "--setup-result", str(result), "--no-browser"]
        run = LauncherRun(argv, self.env, (self.root / f"launcher-{number}.stdout.log",
                                           self.root / f"launcher-{number}.stderr.log"))
        self.runs.append(run)

        def probe():
            data = read_result(result)
            if data is None:
                return None, ["no setup result yet"]
            return data, result_problems(0, data, skipped=skipped, mode=MODE)  # the launcher runs on: no exit code

        run.wait_for("the setup result" + (" (skipped)" if skipped else " (saved)"), probe, RESULT_SECONDS)
        return run

    def wait_running(self, run: LauncherRun, old_boot: str = "") -> str:
        """``RUNNING`` and the manager's health through Caddy; a new ``boot_id`` (a hard stop on
        Windows leaves the last state file behind). Returns the ``boot_id``."""
        state_file = self.settings / "setup" / "launcher_state.json"

        def probe():
            problems = state_problems(read_state(state_file), self.port)
            if problems:
                return None, problems
            status, payload = http_get_json(self.base_url + "/api/health/")
            problems = health_problems(status, payload, mode="normal")
            if not problems and payload["boot_id"] == old_boot:
                problems = ["the manager health still shows the first start's boot_id"]
            return (payload or {}).get("boot_id"), problems

        return run.wait_for("RUNNING with the manager's health", probe, RUNNING_SECONDS)

    def first_start(self) -> tuple[str, str]:
        """Step 2; returns ``(completed_at, boot_id)``."""
        run = self.start(1, skipped=False)
        boot_id = self.wait_running(run)
        _fail_on(health_problems(*http_get_json(self.worker_url + "/api/health/"), mode=None), "worker page health")
        status, body = login_call(self.base_url, ADMIN_USERNAME, self.password)
        _fail_on(login_problems(status, body, ADMIN_USERNAME), "admin login")
        for method, path, expected, piece in PAGES:
            status, _, body = http_call(self.base_url + path, method)
            _fail_on(page_problems(f"{method} {path}", status, body, expected=expected, piece=piece), "manager pages")
        admin = AdminSession(self.base_url, ADMIN_USERNAME, self.password)
        for path, piece in ADMIN_PAGES:
            _fail_on(page_problems(f"GET {path}", 200, admin.page(path), expected=200, piece=piece), "admin pages")
        check_second_step(admin, self.password)
        check_running_manager(self.base_url, ADMIN_USERNAME, self.password, self.ffmpeg,
                              self.settings / "manager")
        text, _size = read_log_from(self.settings / "logs" / LOG_NAME, 0)
        completed_at, problems = finished_problems(self.settings / "sethlans.ini", MODE)
        problems += (log_problems(text, self.answers, skipped=False, mode=MODE)
                     + used_problems(self.settings / "setup" / "answers_used", self.sha256)
                     + unchanged_problems(self.answers, self.sha256) + old_file_problems(self.root, self.settings))
        _fail_on(problems, "after the first start")
        print("Step 2 passed: saved, RUNNING, manager and worker page health, the admin logs in, the API "
              "documentation, schema and CSRF pages, its own FFmpeg makes every "
              "video, the log and answers_used written, the answers file unchanged")
        self.stop_runs()
        _fail_on(leak_problems(self.root, {"admin password": self.password, "worker page password": self.ui_password},
                               {"worker page password": self.ui_file}), "leak scan")
        return completed_at, boot_id

    def second_start(self, completed_at: str, old_boot: str) -> None:
        """Step 3."""
        log = self.settings / "logs" / LOG_NAME
        _text, offset = read_log_from(log, 0)
        run = self.start(2, skipped=True)
        text, _size = read_log_from(log, offset)
        again, problems = finished_problems(self.settings / "sethlans.ini", MODE)
        if again != completed_at:
            problems.append(f"[setup] completed_at changed from {completed_at!r} to {again!r}")
        _fail_on(problems + log_problems(text, self.answers, skipped=True, mode=MODE), "after the second setup")
        self.wait_running(run, old_boot)
        _fail_on(unchanged_problems(self.answers, self.sha256), "after the second start")
        print("Step 3 passed: the second run skipped, setup still finished, RUNNING again")
        self.stop_runs()

    def stop_runs(self) -> None:
        left = stop_all(self.runs)
        if left:
            raise SmokeFailure(f"still running after the stop: PIDs {', '.join(left)}")

    def dump(self) -> None:
        """Print the logs once, passwords redacted (the watchdog and a failing step may both ask)."""
        if not self._dumped.acquire(blocking=False):
            return
        logs = [path for run in self.runs for path in run.logs]
        folder = self.settings / "logs"
        logs += sorted(path for path in folder.glob("*.log") if path.is_file()) if folder.is_dir() else []
        dump_logs(*logs, redact=self.secrets)

    def abort(self) -> None:
        """Watchdog: every process ended at once, then the logs (the scratch folder stays)."""
        steps = [self.hashing.stop] + [run.kill for run in self.runs] + [self.dump]
        for step in steps:
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - the watchdog exits anyway
                err(f"watchdog clean-up step failed: {exc!r}")

    def close(self) -> None:
        stop_all(self.runs)
        for run in self.runs:
            run.close()
        shutil.rmtree(self.root, ignore_errors=True)


def run(smoke: InstallSmoke) -> None:
    print(f"Install smoke: scratch {smoke.root}, settings {smoke.settings}, manager port {smoke.port}")
    smoke.write_answers()
    smoke.second_start(*smoke.first_start())


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bin-root", required=True, help="folder holding manager/run_manager")
    parser.add_argument("--launcher-dir",
                        help="folder holding the launcher (run_launcher, or the macOS app's sethlans); "
                             "default: <bin-root>/launcher")
    parser.add_argument("--manager-port", type=int, default=0,
                        help="the manager's HTTPS port in the answers file (default: a free port)")
    args = parser.parse_args(argv)
    if not 0 <= args.manager_port <= 65535:
        parser.error("--manager-port must be 0 (a free port) or a port number")
    args.bin_root = pathlib.Path(args.bin_root).resolve()
    args.launcher_dir = (pathlib.Path(args.launcher_dir).resolve() if args.launcher_dir
                         else args.bin_root / "launcher")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        smoke = InstallSmoke(args.bin_root, args.launcher_dir, args.manager_port)
    except (OSError, SmokeFailure) as exc:
        err(f"INSTALL SMOKE FAILED: {exc}")
        return 1
    install_wall_clock_watchdog(WALL_CLOCK_SECONDS, on_expire=smoke.abort)
    try:
        run(smoke)
    except Exception as exc:  # noqa: BLE001 - every failure dumps the logs and exits 1
        stop_all(smoke.runs)
        if not isinstance(exc, SmokeFailure):
            traceback.print_exc()
        err(f"INSTALL SMOKE FAILED: {redact_text(str(exc), smoke.secrets)}")
        smoke.dump()
        return 1
    finally:
        smoke.close()
    print("All install smoke checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
