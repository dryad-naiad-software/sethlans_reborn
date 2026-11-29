# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A real ``run_manager --setup --answers <file>`` child for integration tests (FR-SM-6).

The child gets ``setup_process.child_env``: no ``SETHLANS_*`` variable of
the test process, ``LOCALAPPDATA`` and ``SETHLANS_SETTINGS_DIR`` under the
test's folder, and free Waitress ports (the loopback ports setup keeps
for the manager). With ``fake_worker`` the child runs through
``tests/integration/frontend/_setup_mode_fake_worker.py``, so its worker
program is ``_fake_worker_cli.py`` answering from that folder's script.

Answers and secret files are written owner-only (``write_secret``) in an
owner-only folder (``secret_folder``), as unattended setup requires
(FR-UA-3). A child still running after ``timeout`` is ended with every
process it started (``setup_process.end_tree``, #343).
"""
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from shared import owner_only_acl

from .setup_process import REPO_ROOT, RUN_MANAGER, child_env, distinct_free_ports, end_tree

FAKE_STARTER = REPO_ROOT / "tests" / "integration" / "frontend" / "_setup_mode_fake_worker.py"
RUN_TIMEOUT_S = 90.0


def secret_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "secrets"
    owner_only_acl.create_owner_only_dir(folder)
    return folder


def write_secret(path: Path, data: bytes) -> Path:
    """Write ``data`` to a new owner-only file at ``path``."""
    fd = owner_only_acl.create_owner_only_file(path)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return path


@dataclass
class AnswersRun:
    code: int
    stdout: str
    stderr: str

    @property
    def result(self) -> dict:
        lines = self.stdout.splitlines()
        assert len(lines) == 1, self.stdout + self.stderr
        return json.loads(lines[0])


def run_answers(tmp_path: Path, settings_dir: Path, answers_path: Path, *, extra_env: Optional[dict] = None,
                fake_worker: Optional[Path] = None) -> AnswersRun:
    """Run ``run_manager --setup --answers answers_path`` to its end."""
    public, internal = distinct_free_ports(2)
    env = child_env(tmp_path, settings_dir, {
        "SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC": str(public),
        "SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL": str(internal),
        "PYTHONIOENCODING": "utf-8",
        **(extra_env or {}),
    })
    program = RUN_MANAGER
    if fake_worker is not None:
        program = FAKE_STARTER
        env["SETUP_TEST_FAKE_WORKER_DIR"] = str(fake_worker)
    proc = subprocess.Popen(  # nosec B603 - fixed argv
        [sys.executable, str(program), "--setup", "--answers", str(answers_path)], cwd=str(REPO_ROOT), env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=RUN_TIMEOUT_S)
    finally:
        end_tree(proc)
    return AnswersRun(proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))


def hash_password(tmp_path: Path, settings_dir: Path, password: str) -> str:
    """``run_manager --hash-password`` with ``password`` on stdin (FR-UA-2); the printed hash."""
    env = child_env(tmp_path, settings_dir, {})
    done = subprocess.run(  # nosec B603 - fixed argv
        [sys.executable, str(RUN_MANAGER), "--hash-password"], cwd=str(REPO_ROOT), env=env,
        input=(password + "\n").encode("utf-8"), capture_output=True, timeout=RUN_TIMEOUT_S, check=True)
    return done.stdout.decode("ascii").strip()
