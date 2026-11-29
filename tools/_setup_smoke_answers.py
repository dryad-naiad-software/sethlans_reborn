# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Step 7 of ``tools/setup_smoke.py``: unattended setup from an answers file (FR-SM-6, FR-UA-2).

Against the same built ``run_manager``, in a scratch folder of its own
(separate from the HTTP steps' one):

a. ``run_manager --hash-password`` with a password on stdin prints one
   ``pbkdf2_sha256$`` hash (this also proves stdin reaches a windowed
   ``run_manager.exe``);
b. an owner-only answers file (manager mode, SQLite, the admin's
   username, email and that hash) is written in an owner-only folder
   (FR-UA-3);
c. ``run_manager --setup --answers <file>``: exit 0 and exactly one JSON
   line ``{"ok": true, "mode": "manager", "errors": []}``;
   ``sethlans.ini`` is finished (``settings_file.setup_finished``),
   owner-only and holds that hash; the plain password is in no file and
   no output; the answers file is unchanged, ``setup/answers_used``
   lists its SHA-256 and the unattended-setup log exists;
d. the same command again: exit 0, ``ok`` true with ``skipped``, and
   ``sethlans.ini`` unchanged.

Every process goes through a ``ChildTracker``: bounded by a timeout,
ended with its whole tree (by pid, never by command line).
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import pathlib
import secrets
import shutil
import tempfile

from _setup_smoke_checks import ADMIN_EMAIL, ADMIN_USERNAME, PBKDF2_PREFIX, ini_problems, scan_files
from _setup_smoke_proc import ChildTracker, SmokeFailure, child_env, free_ports, scratch_folders
from _smoke_common import err

from shared import owner_only_acl, settings_file

HASH_SECONDS = 60
ANSWERS_SECONDS = 60
SAVED_RESULT = {"ok": True, "mode": "manager", "errors": []}


def answers_text(data_dir: pathlib.Path, port: int, password_hash: str) -> str:
    """The answers file: manager mode on SQLite, loopback bind, the admin by hash (FR-UA-1, -2)."""
    return (
        "[setup]\nmode = manager\n\n"
        f"[paths]\ndata_dir = {data_dir}\n\n"
        f"[server]\nhost = 127.0.0.1\nport = {port}\n\n"
        "[database]\nengine = sqlite\n\n"
        f"[admin]\nusername = {ADMIN_USERNAME}\nemail = {ADMIN_EMAIL}\npassword_hash = {password_hash}\n"
    )


def hash_problems(code: int, stdout: bytes) -> tuple[str, list[str]]:
    """``(hash, problems)`` of ``--hash-password``: exit 0 and one ``pbkdf2_sha256$`` line."""
    if code != 0:
        return "", [f"--hash-password exited {code}, expected 0"]
    lines = stdout.decode("utf-8", errors="replace").splitlines()
    if len(lines) != 1:
        return "", [f"--hash-password printed {len(lines)} lines, expected exactly 1"]
    if not lines[0].startswith(PBKDF2_PREFIX):
        return "", [f"--hash-password did not print a {PBKDF2_PREFIX!r} hash"]
    return lines[0], []


def _skipped_problems(answer: dict, skipped: bool) -> list[str]:
    why = answer.get("skipped")
    if not skipped:
        return [] if "skipped" not in answer else [f"the run was skipped ({why!r}), expected it to save"]
    if not isinstance(why, str) or not why:
        return [f"expected a 'skipped' reason, got {why!r}"]
    return []


def result_problems(code: int, stdout: bytes, *, skipped: bool, mode: str = "manager") -> list[str]:
    """``--setup --answers`` result: exit 0 and one JSON line, saved or (``skipped``) skipped (FR-UA-5).

    The launcher's ``--setup-result`` file has the same one line (``tools/install_smoke.py``)."""
    expected = dict(SAVED_RESULT, mode=mode)
    problems = [] if code == 0 else [f"exit code {code}, expected 0"]
    lines = stdout.decode("utf-8", errors="replace").splitlines()
    if len(lines) != 1:
        return problems + [f"printed {len(lines)} lines on stdout, expected exactly 1"]
    try:
        answer = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        return problems + [f"the result line is not JSON: {exc}"]
    if not isinstance(answer, dict):
        return problems + ["the result line is not a JSON object"]
    core = {key: answer.get(key) for key in expected}
    if core != expected or set(answer) - set(expected) - {"skipped"}:
        problems.append(f"the result is {answer!r}, expected {expected!r}"
                        + (" with 'skipped'" if skipped else ""))
    return problems + _skipped_problems(answer, skipped)


def settings_problems(ini: pathlib.Path, password: str, password_hash: str) -> list[str]:
    """``sethlans.ini`` after the unattended run: finished, owner-only, the given hash, no plain password."""
    try:
        data = ini.read_bytes()
    except OSError as exc:
        return [f"cannot read {ini}: {exc}"]
    text = data.decode("utf-8", errors="replace")
    problems = ini_problems(text)
    finished = settings_file.setup_finished(ini)
    if finished != "manager":
        problems.append(f"setup_finished() is {finished!r}, expected 'manager'")
    if password.encode("utf-8") in data:
        problems.append("the plain admin password is in sethlans.ini")
    parser = configparser.RawConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except configparser.Error:
        return problems  # ini_problems has already named it
    if parser.get("first_admin", "password_hash", fallback="") != password_hash:
        problems.append("[first_admin] password_hash is not the hash from --hash-password")
    if not owner_only_acl.verify_owner_only(ini):
        problems.append(f"{ini} is not owner-only")
    return problems


def used_problems(used: pathlib.Path, sha256: str) -> list[str]:
    """``setup/answers_used`` lists the answers file's SHA-256 (FR-UA-6)."""
    try:
        content = json.loads(used.read_text(encoding="utf-8"))
        listed = [entry.get("sha256") for entry in content["used"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return [f"{used} is missing or not the documented list ({type(exc).__name__})"]
    return [] if sha256 in listed else [f"{used} does not list the answers file's SHA-256"]


def write_owner_only(folder: pathlib.Path, name: str, text: str) -> pathlib.Path:
    """``text`` in a new owner-only file ``name`` inside a new owner-only ``folder`` (FR-UA-3)."""
    if not owner_only_acl.create_owner_only_dir(folder):
        raise SmokeFailure(f"{folder} already existed; the answers folder must be new")
    path = folder / name
    fd = owner_only_acl.create_owner_only_file(path)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    return path


def _fail_on(problems: list[str], step: str) -> None:
    if problems:
        raise SmokeFailure(f"{step}: " + "; ".join(problems))


class AnswersSmoke:
    """Step 7's scratch folder, environment and processes."""

    def __init__(self, parent: pathlib.Path):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="sethlans-answers-smoke-", dir=parent))
        self.settings = self.root / "settings"
        self.data_root = self.root / "data"
        self.answers_dir = self.root / "answers"
        self.log = self.settings / "logs" / "unattended-setup.log"
        for folder in scratch_folders(self.root).values():
            folder.mkdir()
        public, internal, setup, self.server_port = free_ports(4)
        env = child_env(os.environ, self.root, self.settings,
                        {"public": public, "internal": internal, "setup": setup})
        self.children = ChildTracker(env)
        self.password = "Smoke-" + secrets.token_urlsafe(24)

    def _run(self, argv: list[str], stdin: bytes, timeout: float, step: str) -> tuple[int, bytes]:
        code, out, errs = self.children.run(argv, stdin, timeout)
        if self.password.encode("utf-8") in out + errs:
            raise SmokeFailure(f"{step}: the plain admin password is in the output")
        if code != 0:
            err(f"{step} exited {code}; stderr (tail): {errs[-800:].decode('utf-8', errors='replace')}")
        return code, out

    def password_hash(self, manager: list[str]) -> str:
        """Step 7a."""
        code, out = self._run(manager + ["--hash-password"], (self.password + "\n").encode("utf-8"),
                              HASH_SECONDS, "--hash-password")
        found, problems = hash_problems(code, out)
        _fail_on(problems, "--hash-password")
        print("Step 7a passed: --hash-password read stdin and printed a pbkdf2_sha256 hash")
        return found

    def run_answers(self, manager: list[str], answers: pathlib.Path, *, skipped: bool) -> None:
        argv = manager + ["--setup", "--answers", str(answers)]
        code, out = self._run(argv, b"", ANSWERS_SECONDS, "--setup --answers")
        _fail_on(result_problems(code, out, skipped=skipped), "--setup --answers"
                 + (" (second run)" if skipped else ""))

    def run(self, manager: list[str]) -> None:
        """Steps 7a-d with ``manager`` (the argv that starts ``run_manager``)."""
        password_hash = self.password_hash(manager)
        answers = write_owner_only(self.answers_dir, "answers.ini",
                                   answers_text(self.data_root, self.server_port, password_hash))
        before = answers.read_bytes()
        print(f"Step 7b passed: owner-only answers file {answers}")
        self.run_answers(manager, answers, skipped=False)
        ini = self.settings / "sethlans.ini"
        problems = settings_problems(ini, self.password, password_hash)
        if answers.read_bytes() != before:
            problems.append("the answers file was changed")
        problems += used_problems(self.settings / "setup" / "answers_used", hashlib.sha256(before).hexdigest())
        if not self.log.is_file():
            problems.append(f"no unattended-setup log at {self.log}")
        hits, unreadable = scan_files(self.root, {"admin password": self.password.encode("utf-8")})
        problems += [f"the plain admin password is in {path}" for path in hits["admin password"]]
        problems += [f"could not scan {path}" for path in unreadable]
        _fail_on(problems, "after --setup --answers")
        print("Step 7c passed: saved, exit 0, one result line, sethlans.ini finished with the hash only")
        saved = ini.read_bytes()
        self.run_answers(manager, answers, skipped=True)
        _fail_on([] if ini.read_bytes() == saved else ["sethlans.ini changed"], "second --setup --answers")
        print("Step 7d passed: the second run skipped, exit 0, nothing applied")

    def stop(self) -> None:
        self.children.stop()

    def close(self) -> None:
        self.children.stop()
        shutil.rmtree(self.root, ignore_errors=True)
