# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pure parts of the frozen ``--setup --answers`` smoke step (``tools/_setup_smoke_answers.py``).

The build-time smoke runs ``run_manager
--hash-password`` and ``run_manager --setup --answers`` against the
frozen bundle (FR-SM-6, FR-UA-2). These tests pin that each check passes
a good answer and names a bad one; the step itself runs only in CI.
"""
import configparser
import datetime
import json
import pathlib

import pytest

import _setup_smoke_answers as step
from _setup_smoke_proc import SmokeFailure

HASH = "pbkdf2_sha256$1000000$salt$hash"
PASSWORD = "Smoke-plain-password"
SAVED = {"ok": True, "mode": "manager", "errors": []}
SKIPPED = {**SAVED, "skipped": "Setup is already finished."}


def _line(answer) -> bytes:
    return (json.dumps(answer) + "\n").encode("ascii")


def _ini(password_hash=HASH, extra="") -> str:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    return (f"[setup]\nversion = 1\nmode = manager\ncompleted_at = {now}\n\n"
            f"[first_admin]\nusername = smokeadmin\npassword_hash = {password_hash}\n{extra}")


def test_answers_text_is_manager_mode_with_the_hash_only():
    """FR-SM-6, FR-UA-1, -2: manager mode on SQLite, the admin by hash; no plain password key."""
    parser = configparser.RawConfigParser(interpolation=None)
    parser.read_string(step.answers_text(pathlib.Path("/scratch/data"), 50123, HASH))

    assert parser.get("setup", "mode") == "manager"
    assert parser.get("database", "engine") == "sqlite"
    assert (parser.get("server", "host"), parser.get("server", "port")) == ("127.0.0.1", "50123")
    assert pathlib.Path(parser.get("paths", "data_dir")) == pathlib.Path("/scratch/data")
    assert parser.get("admin", "password_hash") == HASH
    assert not {"password", "password_file"} & set(parser.options("admin"))


@pytest.mark.parametrize("code, stdout, expected_hash, problem", [
    (0, (HASH + "\n").encode(), HASH, None),
    (1, b"", "", "exited 1"),
    (0, (HASH + "\nmore\n").encode(), "", "2 lines"),
    (0, b"argon2$x\n", "", "pbkdf2_sha256"),
])
def test_hash_problems(code, stdout, expected_hash, problem):
    """FR-UA-2: --hash-password exits 0 with one pbkdf2_sha256$ line."""
    found, problems = step.hash_problems(code, stdout)

    assert found == expected_hash
    assert (problem is None and not problems) or (problem in "; ".join(problems))


@pytest.mark.parametrize("answer, skipped", [(SAVED, False), (SKIPPED, True)])
def test_result_problems_accepts_saved_and_skipped(answer, skipped):
    """FR-SM-6: one JSON line, saved first, skipped on the second run."""
    assert step.result_problems(0, _line(answer), skipped=skipped) == []


@pytest.mark.parametrize("code, stdout, skipped, problem", [
    (2, _line(SAVED), False, "exit code 2"),
    (0, _line(SAVED) + _line(SAVED), False, "2 lines"),
    (0, b"not json\n", False, "not JSON"),
    (0, _line({"ok": False, "mode": "manager", "errors": ["bad"]}), False, "expected"),
    (0, _line({**SAVED, "extra": 1}), False, "expected"),
    (0, _line(SKIPPED), False, "was skipped"),
    (0, _line(SAVED), True, "'skipped' reason"),
])
def test_result_problems_names_a_bad_result(code, stdout, skipped, problem):
    """FR-SM-6 result contract (exit 0, exactly one line, ok/mode/errors[, skipped]): each fault is named."""
    assert problem in "; ".join(step.result_problems(code, stdout, skipped=skipped))


@pytest.mark.parametrize("ini_args, finished, problem", [
    ({}, "manager", None),
    ({"extra": f"password = {PASSWORD}\n"}, "manager", "plain admin password"),
    ({"password_hash": "pbkdf2_sha256$1$other$hash"}, "manager", "not the hash"),
    ({}, None, "setup_finished() is None"),
], ids=["good", "plain-password", "other-hash", "not-finished"])
def test_settings_problems(tmp_path, mocker, ini_args, finished, problem):
    """FR-SM-6, FR-UA-2: sethlans.ini is finished, holds the given hash and no plain password.

    #956: the text is made here, not at collection: the check refuses an old ``completed_at``.
    """
    mocker.patch.object(step.settings_file, "setup_finished", return_value=finished)
    mocker.patch.object(step.owner_only_acl, "verify_owner_only", return_value=True)
    ini = tmp_path / "sethlans.ini"
    ini.write_text(_ini(**ini_args), encoding="utf-8")

    problems = step.settings_problems(ini, PASSWORD, HASH)

    assert (problem is None and not problems) or (problem in "; ".join(problems))


@pytest.mark.parametrize("content, problem", [
    ({"version": 1, "used": [{"path": "x", "sha256": "abc"}]}, None),
    ({"version": 1, "used": [{"path": "x", "sha256": "other"}]}, "does not list"),
    (None, "missing"),
])
def test_used_problems(tmp_path, content, problem):
    """FR-UA-6: setup/answers_used lists the answers file's SHA-256 after the saved run."""
    used = tmp_path / "answers_used"
    if content is not None:
        used.write_text(json.dumps(content), encoding="utf-8")

    problems = step.used_problems(used, "abc")

    assert (problem is None and not problems) or (problem in "; ".join(problems))


def test_write_owner_only_refuses_an_existing_folder(tmp_path, mocker):
    """FR-UA-3: the answers folder is made owner-only from birth, never an existing one reused."""
    mocker.patch.object(step.owner_only_acl, "create_owner_only_dir", return_value=False)
    create_file = mocker.patch.object(step.owner_only_acl, "create_owner_only_file")

    with pytest.raises(SmokeFailure, match="already existed"):
        step.write_owner_only(tmp_path, "answers.ini", "[setup]\n")
    create_file.assert_not_called()
