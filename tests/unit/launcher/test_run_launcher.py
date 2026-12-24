# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.run_launcher` (FR-LN-5, FR-LN-7, FR-UA-5, FR-UA-8, FR-IN-5)."""

from __future__ import annotations

import json
import logging
import os
import subprocess

import pytest

from launcher import loop_decisions as ld
from launcher import reset_setup, run_launcher, unattended
from launcher.login_start import result as login_result

SECRETS = {"SETHLANS_ADMIN_PASSWORD": "admin-secret", "SETHLANS_SETUP_ADMIN_PASSWORD": "setup-secret",
           "SETHLANS_TRAY_IPC_SECRET": "stray"}


class _LiveTray:
    pid = 4242

    def poll(self):
        return None

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired("tray", timeout)

    def terminate(self):
        pass

    kill = terminate


@pytest.fixture
def boot(mocker, monkeypatch, settings_dir):
    """main() with the lock, logging and the loop mocked; the real scrub and tray start."""
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(run_launcher.cascade, "TRAY_GRACE_SECONDS", 0)  # the stand-in tray never ends by itself
    m = mocker.MagicMock()
    m.lock = mocker.patch.object(run_launcher, "acquire_single_instance_lock", return_value=object())
    mocker.patch.object(run_launcher, "release_lock")
    mocker.patch("launcher.logging_setup.configure")
    mocker.patch.object(run_launcher.supervision, "install_signal_handlers")
    mocker.patch.object(run_launcher.supervision, "start_ipc_poll_thread")
    m.headless = mocker.patch.object(run_launcher.browser_launch, "is_headless", return_value=False)
    m.seen_env = {}

    def popen(cmd, **kwargs):
        m.seen_env.update(os.environ)
        m.tray_env = kwargs["env"]
        state_file = settings_dir / "setup" / "launcher_state.json"
        m.state_at_tray_start = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else None
        return _LiveTray()

    m.popen = mocker.patch("launcher.components.subprocess.Popen", side_effect=popen)
    m.loop = mocker.patch.object(run_launcher.machine_loop, "run_loop", return_value=0)
    m.reset = mocker.patch.object(run_launcher.reset_setup, "reset_stopped")
    return m


def test_main_scrubs_before_the_first_spawn(boot, settings_dir):
    """FR-LN-7 (6a gate): the setup secrets are out of the launcher's own environment
    before the first child starts, the settings location is exported, and only the tray
    gets the tray secret."""
    assert run_launcher.main(["--no-browser"]) == 0

    boot.popen.assert_called_once()
    assert not set(SECRETS) & set(boot.seen_env)
    assert boot.seen_env["SETHLANS_SETTINGS_DIR"] == os.path.abspath(settings_dir)
    assert boot.tray_env["SETHLANS_TRAY_IPC_SECRET"] != "stray"
    assert "SETHLANS_ADMIN_PASSWORD" not in boot.tray_env
    boot.loop.assert_called_once()


def test_reset_setup_while_running_is_refused_and_changes_nothing(boot, capsys):
    """While Sethlans runs (the lock is held) --reset-setup refuses with
    the tray hint and changes nothing."""
    boot.lock.return_value = None

    assert run_launcher.main(["--reset-setup", "--no-browser"]) == 1

    assert reset_setup.REFUSED in capsys.readouterr().err
    boot.reset.assert_not_called()
    boot.popen.assert_not_called()


def test_reset_setup_when_not_running_resets_then_starts(boot):
    """FR-RS-1: not running, the flag is the confirmation: reset at once,
    then the launcher starts (into SETUP)."""
    order = []
    boot.reset.side_effect = lambda: order.append("reset")
    boot.loop.side_effect = lambda ctx: order.append("loop") or 0

    assert run_launcher.main(["--reset-setup", "--no-browser"]) == 0
    assert order == ["reset", "loop"]


def test_already_running_starts_nothing(boot, capsys):
    """FR-14b: a second launcher on the same settings folder only says so."""
    boot.lock.return_value = None
    assert run_launcher.main(["--no-browser"]) == 0
    assert "already running" in capsys.readouterr().err
    boot.popen.assert_not_called()


def test_the_end_of_the_session_is_watched_before_the_tray_starts(boot, _no_session_end_window):
    """#690: so it is noticed in every state of the loop."""
    boot.popen.side_effect = lambda *_a, **_k: _no_session_end_window.assert_called_once_with() or _LiveTray()

    assert run_launcher.main([]) == 0

    boot.popen.assert_called_once()


def test_tray_starts_with_a_fresh_starting_state(boot, settings_dir):
    """6c review F1: a STOPPING (or, after a crash, RUNNING) state left by the last run
    is replaced by STARTING before the tray starts, so the tray never shows it."""
    (settings_dir / "setup").mkdir(parents=True)
    (settings_dir / "setup" / "launcher_state.json").write_text(
        json.dumps({"state": "RUNNING", "port": 8080, "reason": None}), encoding="utf-8")
    assert run_launcher.main(["--no-browser"]) == 0
    assert boot.state_at_tray_start == {
        "state": "STARTING", "port": None, "reason": None, "start_at_login": None, "start_at_login_note": None}


@pytest.mark.parametrize("system, tray", [("Linux", False), ("Windows", True), ("Darwin", True)])
def test_only_headless_linux_runs_without_a_tray(boot, mocker, caplog, system, tray):
    """Headless Linux: with no display the launcher carries on without a tray,
    with one clear log line, and the loop gets no tray; Windows and macOS start it as before."""
    boot.headless.return_value = True
    mocker.patch.object(run_launcher.platform, "system", return_value=system)

    with caplog.at_level(logging.WARNING, logger="launcher.run_launcher"):
        assert run_launcher.main(["--no-browser"]) == 0

    assert boot.popen.called is tray
    assert (boot.loop.call_args.args[0].tray is None) is not tray
    assert (run_launcher.NO_TRAY in caplog.text) is not tray


@pytest.fixture
def setup_file(boot, mocker):
    """``unattended.run`` mocked: records the env it got and what the launcher had then."""
    boot.unattended = mocker.patch.object(run_launcher.unattended, "run")

    def run(answers, result_path, setup_env, take_lock):
        boot.unattended_env = dict(setup_env)
        boot.passed_env = setup_env
        boot.environ_then = dict(os.environ)
        return boot.outcome

    boot.unattended.side_effect = run
    boot.outcome = unattended.Outcome(0, {"ok": True, "mode": "manager", "errors": []})
    return boot


def test_only_the_unattended_child_gets_the_setup_values(setup_file):
    """FR-LN-7: the SETHLANS_SETUP_* values removed at start go to unattended setup alone
    (never SETHLANS_ADMIN_* or the tray secret); the launcher's own environment stays clean;
    --setup-only exits with setup's code and starts no tray or loop (FR-UA-5, -8)."""
    assert run_launcher.main(["--setup-file", "a.ini", "--setup-only"]) == 0

    assert setup_file.unattended_env == {"SETHLANS_SETUP_ADMIN_PASSWORD": "setup-secret"}
    assert not set(SECRETS) & set(setup_file.environ_then)
    setup_file.popen.assert_not_called()
    setup_file.loop.assert_not_called()


@pytest.fixture
def login(setup_file, mocker):
    """``login_start.apply`` faked: nothing touches a real login entry."""
    return mocker.patch.object(run_launcher.login_control.login_start, "apply")


def test_a_saved_setup_only_run_applies_the_login_entry_and_a_failure_changes_nothing(setup_file, login, caplog):
    """FR-AL-3: at the end of a saved --setup-only run the entry is applied; a failure is a log warning
    only: the exit code and the result stay as setup made them."""
    login.return_value = login_result.Result(login_result.FAILED, "Could not set start at login: boom")

    assert run_launcher.main(["--setup-file", "a.ini", "--setup-only"]) == 0

    login.assert_called_once_with(True, custom_location=True)  # the test env sets SETHLANS_SETTINGS_FILE
    assert "Could not set start at login: boom" in caplog.text
    assert setup_file.outcome.result["ok"] is True


def test_a_setup_only_run_that_did_not_save_applies_nothing(setup_file, login):
    """FR-AL-3: a failed setup leaves the login entry alone."""
    setup_file.outcome = unattended.Outcome(1, {"ok": False, "mode": None, "errors": ["bad"]})

    assert run_launcher.main(["--setup-file", "a.ini", "--setup-only"]) == 1

    login.assert_not_called()


@pytest.mark.parametrize("code, result, loop_kind", [
    pytest.param(0, {"ok": True, "mode": "manager", "errors": []}, ld.SETUP_UNATTENDED, id="saved-goes-on"),
    pytest.param(0, {"ok": True, "mode": "manager", "errors": [], "skipped": "done"}, None, id="skipped-goes-on"),
    pytest.param(1, {"ok": False, "mode": None, "errors": ["bad"]}, "exit", id="invalid-exits"),
])
def test_without_setup_only_a_saved_or_skipped_setup_goes_on(setup_file, code, result, loop_kind):
    """FR-UA-8: without --setup-only a saved setup goes on into the loop as right after a
    setup (STARTING, browser on RUNNING); a skipped one as a normal start; a failed one exits."""
    setup_file.outcome = unattended.Outcome(code, result)

    assert run_launcher.main(["--setup-file", "a.ini"]) == code

    if loop_kind == "exit":
        setup_file.loop.assert_not_called()
    else:
        assert setup_file.loop.call_args.args[0].setup_kind == loop_kind


def test_unattended_clears_the_setup_values_once_it_ran(setup_file):
    """8c review item 8, FR-LN-7: the SETHLANS_SETUP_* values are dropped from memory once
    unattended setup has run."""
    setup_env = {"SETHLANS_SETUP_ADMIN_PASSWORD": "setup-secret"}
    args = run_launcher.parse_args(["--setup-file", "a.ini", "--setup-only"], "0")

    assert run_launcher._unattended(args, setup_env) == 0

    assert setup_file.unattended_env == {"SETHLANS_SETUP_ADMIN_PASSWORD": "setup-secret"} and setup_env == {}


def test_what_starts_after_a_saved_unattended_setup_gets_no_setup_values(setup_file):
    """8c review item 8, FR-LN-7: after a saved unattended setup the loop's children and the
    tray get no SETHLANS_SETUP_* value, and the launcher holds none any more."""
    seen = {}
    setup_file.loop.side_effect = lambda ctx: seen.update(
        env=run_launcher.child_env.child_env(), held=dict(setup_file.passed_env)) or 0

    assert run_launcher.main(["--setup-file", "a.ini"]) == 0

    for env in (seen["env"], setup_file.tray_env):
        assert not [name for name in env if name.upper().startswith("SETHLANS_SETUP_")]
    assert seen["held"] == {}


def test_remove_data_takes_no_launcher_lock_and_starts_nothing(boot, mocker):
    """FR-IN-5: --remove-data runs on its own (it takes the lock itself, without making the
    settings folder or its log), with its result file, and returns its code."""
    remove = mocker.patch.object(run_launcher.remove_data, "run", return_value=1)

    assert run_launcher.main(["--remove-data", "--remove-data-result", "r.json"]) == 1

    remove.assert_called_once_with("r.json")
    boot.lock.assert_not_called()
    boot.popen.assert_not_called()


def test_a_distrusted_lock_file_stops_the_launcher_with_its_message(boot, capsys, tmp_path):
    """#360: a lock file that is refused ends the start with the reason and exit 1, no traceback."""
    error = run_launcher.LockFileError(tmp_path / ".launcher.lock", "belongs to another account")
    boot.lock.side_effect = error
    assert run_launcher.main(["--no-browser"]) == 1
    assert str(error) in capsys.readouterr().err
    boot.loop.assert_not_called()
    boot.popen.assert_not_called()


def test_a_refused_settings_folder_stops_the_launcher_with_its_message(boot, capsys, mocker, settings_dir):
    """#360: an existing folder on a drive without file owners ends the start with the NTFS
    message and exit 1, no traceback and nothing started."""
    settings_dir.mkdir(parents=True, exist_ok=True)
    mocker.patch("shared.owner_only_acl.is_owned_by_current_user", return_value=False)
    mocker.patch("shared.owner_only_acl.is_owned_by_everyone", return_value=True)
    assert run_launcher.main(["--no-browser"]) == 1
    assert "must be on an NTFS drive" in capsys.readouterr().err
    boot.lock.assert_not_called()
    boot.popen.assert_not_called()
    boot.loop.assert_not_called()
