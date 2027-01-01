# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The checks of the frozen install smoke (``tools/_install_smoke_checks.py``).

The smoke itself runs only in CI against a frozen build. These tests pin
that each check passes a good answer and names a bad one, so a smoke
failure says what went wrong: the launcher's result file and state
(FR-UA-5, -8), the unattended-setup log and the skip (FR-UA-5, -6),
health and the admin's login (AC-12), and the files setup leaves
(FR-UA-4, AC-5, AC-7).
"""
import hashlib
import json

import pytest

import _install_smoke_checks as checks
from _setup_smoke_answers import result_problems

MODE = "manager_worker"
NOW = "2026-11-29T12:00:00+00:00"


def _joined(problems) -> str:
    return "; ".join(problems)


@pytest.mark.parametrize("content, expected", [
    (None, None), (b"", None), (b'{"ok": true', None), (b'{"ok": true}\n', b'{"ok": true}\n'),
], ids=["missing", "created-empty", "half-written", "written"])
def test_read_result_waits_for_the_whole_line(tmp_path, content, expected):
    """FR-UA-5: the launcher creates the result file first and writes its one line later."""
    path = tmp_path / "result.json"
    if content is not None:
        path.write_bytes(content)
    assert checks.read_result(path) == expected


def test_the_launcher_result_is_checked_with_its_mode():
    """FR-UA-5: the result file's line for manager_worker passes with that mode and is named otherwise."""
    line = (json.dumps({"ok": True, "mode": MODE, "errors": []}) + "\n").encode()
    assert result_problems(0, line, skipped=False, mode=MODE) == []
    assert "expected" in _joined(result_problems(0, line, skipped=False))


@pytest.mark.parametrize("state, problem", [
    ({"state": "RUNNING", "port": 50001, "reason": None}, None),
    (None, "no launcher state"),
    ({"state": "STARTING", "port": None, "reason": None}, "'STARTING'"),
    ({"state": "RUNNING", "port": 8080, "reason": None}, "not 50001"),
    ({"state": "RUNNING", "port": 50001, "reason": "The worker did not start"}, "worker did not start"),
], ids=["running", "none", "starting", "other-port", "worker-note"])
def test_state_problems(state, problem):
    """FR-UA-8: RUNNING on the answers file's port, with no note that the worker did not start."""
    problems = checks.state_problems(state, 50001)
    assert problems == [] if problem is None else problem in _joined(problems)


@pytest.mark.parametrize("status, payload, mode, problem", [
    (200, {"mode": "normal", "boot_id": "b1", "version": "v"}, "normal", None),
    (200, {"boot_id": "w1"}, None, None),
    (0, None, "normal", "answered 0"),
    (200, {"mode": "setup", "boot_id": "b1"}, "normal", "not 'normal'"),
    (200, {"mode": "normal"}, "normal", "no boot_id"),
], ids=["manager", "worker-page", "down", "setup-mode", "no-boot-id"])
def test_health_problems(status, payload, mode, problem):
    """FR-UA-8: the running manager answers mode normal through Caddy; the worker page answers a boot_id."""
    problems = checks.health_problems(status, payload, mode=mode)
    assert problems == [] if problem is None else problem in _joined(problems)


@pytest.mark.parametrize("status, body, problem", [
    (200, b'{"username": "smokeadmin", "is_staff": true}', None),
    (401, b'{"detail": "Wrong username or password."}', "401"),
    (200, b"<html>", "not JSON"),
    (200, b'{"username": "other"}', "not 'smokeadmin'"),
], ids=["ok", "refused", "not-json", "other-user"])
def test_login_problems(status, body, problem):
    """AC-12: the admin the answers file named (by hash) logs in."""
    problems = checks.login_problems(status, body, "smokeadmin")
    assert problems == [] if problem is None else problem in _joined(problems)


@pytest.mark.parametrize("status, body, problem", [
    (403, b"<h1>Forbidden</h1><p>CSRF verification failed.</p>", None),
    (500, b"<h1>Server Error (500)</h1>", "POST / answered 500, not 403"),
    (403, b"<h1>Forbidden</h1>", "without 'CSRF verification failed'"),
], ids=["page", "template-missing", "other-page"])
def test_page_problems(status, body, problem):
    """#724: a page whose template is not in the bundle (500) is named, and so is another page's 403."""
    problems = checks.page_problems("POST /", status, body, expected=403, piece=b"CSRF verification failed")
    assert problems == [] if problem is None else problem in _joined(problems)


@pytest.mark.parametrize("text, skipped, problem", [
    ("x INFO Unattended setup from {a} saved (mode manager_worker)\n", False, None),
    ("x ERROR Unattended setup from {a} not saved (exit 1)\n", False, "does not say"),
    ("x INFO Nothing applied: Setup is already finished.\n", True, None),
    ("x INFO Nothing applied: x\nUnattended setup from {a} saved (mode manager_worker)\n", True, "second run"),
    ("", True, "Nothing applied"),
], ids=["saved", "not-saved", "skipped", "skipped-but-saved", "empty"])
def test_log_problems(tmp_path, text, skipped, problem):
    """FR-UA-5, -6: the log reports the save of this file, and on the second run only a skip."""
    answers = tmp_path / "answers.ini"
    problems = checks.log_problems(text.format(a=answers), answers, skipped=skipped, mode=MODE)
    assert problems == [] if problem is None else problem in _joined(problems)


def test_read_log_from_reads_the_new_part_or_all_after_a_rotation(tmp_path):
    """FR-UA-6: the second run's log lines are told apart from the first run's (or the file rotated)."""
    log = tmp_path / "unattended-setup.log"
    log.write_bytes(b"first\n")
    _text, offset = checks.read_log_from(log, 0)
    log.write_bytes(b"first\nsecond\n")
    assert checks.read_log_from(log, offset) == ("second\n", 13)
    assert checks.read_log_from(log, 100) == ("first\nsecond\n", 13)


@pytest.mark.parametrize("extra, finished, problem", [
    ("", MODE, None),
    ("\n[first_admin]\nusername = smokeadmin\n", MODE, "[first_admin]"),
    ("", None, "setup_finished() is None"),
], ids=["finished", "first-admin-left", "not-finished"])
def test_finished_problems(tmp_path, mocker, extra, finished, problem):
    """FR-UA-6, AC-5: setup finished in manager_worker, no [first_admin] after the first start; the
    completed_at is returned so the second run can show it unchanged."""
    mocker.patch.object(checks.settings_file, "setup_finished", return_value=finished)
    ini = tmp_path / "sethlans.ini"
    ini.write_text(f"[setup]\nversion = 1\nmode = {MODE}\ncompleted_at = {NOW}\n{extra}", encoding="utf-8")

    completed_at, problems = checks.finished_problems(ini, MODE)

    assert completed_at == NOW
    assert problems == [] if problem is None else problem in _joined(problems)


def test_unchanged_problems(tmp_path):
    """FR-UA-4: Sethlans never writes the answers file; a changed one is named."""
    answers = tmp_path / "answers.ini"
    answers.write_bytes(b"[setup]\nmode = manager_worker\n")
    sha256 = hashlib.sha256(answers.read_bytes()).hexdigest()
    assert checks.unchanged_problems(answers, sha256) == []
    answers.write_bytes(b"[setup]\nmode = manager\n")
    assert checks.unchanged_problems(answers, sha256) == ["the answers file was changed"]


def test_leak_problems_allow_a_secret_only_in_its_own_file(tmp_path):
    """AC-5: a plain password is in no file but its own secret file."""
    own = tmp_path / "secrets" / "ui-password.txt"
    own.parent.mkdir()
    own.write_text("ui-secret\n", encoding="utf-8")
    (tmp_path / "launcher.log").write_text("admin-secret leaked\n", encoding="utf-8")

    problems = checks.leak_problems(tmp_path, {"admin password": "admin-secret", "worker page password": "ui-secret"},
                                    {"worker page password": own})

    assert problems == [f"the plain admin password is in {tmp_path / 'launcher.log'}"]


@pytest.mark.parametrize("name, problem", [
    (None, None), ("topology.json", "topology.json exists"), ("setup_token", "setup token"),
], ids=["clean", "old-file", "token"])
def test_old_file_problems(tmp_path, name, problem):
    """AC-7, FR-UA-5: no old setup file anywhere, and unattended setup writes no setup token."""
    settings = tmp_path / "Sethlans"
    (settings / "setup").mkdir(parents=True)
    if name is not None:
        (settings / "setup" / name).write_bytes(b"x")
    problems = checks.old_file_problems(tmp_path, settings)
    assert problems == [] if problem is None else problem in _joined(problems)
