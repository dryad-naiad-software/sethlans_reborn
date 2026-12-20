# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.login_control`: Start at login in the loop (FR-AL-3, FR-AL-6).

``login_start.apply`` is faked, except in the two tests at the end that run it on a fake registry;
no test touches the real registry, a LaunchAgents folder or an autostart folder.
"""

from __future__ import annotations

import json
import os

import pytest

from launcher import child_env, login_control, login_start, setup_state
from launcher import loop_decisions as ld
from launcher.login_start import result as res
from shared import settings_file
from shared.tray import ipc as tray_ipc
from tests.unit.launcher._loop_fakes import make_ctx
from tests.unit.launcher._marker_helpers import SECRET
from tests.unit.launcher.test_login_start import WIN_PROGRAM, FakeRegistry


@pytest.fixture
def world(mocker, monkeypatch, settings_dir):
    """A context on the test settings folder, a fake ``apply`` and the tray's writer secret."""
    monkeypatch.setenv(tray_ipc.ENV_SECRET, SECRET)
    ctx = make_ctx(settings_dir, tray_pid_override=os.getpid())
    ctx.accept_markers_from_now()
    ctx.fake_apply = mocker.patch.object(login_control.login_start, "apply", return_value=res.Result(res.APPLIED))
    setup_state.bind_login_source(lambda: login_control.state_fields(ctx))
    yield ctx
    setup_state.bind_login_source(None)


def _state(settings_dir) -> dict:
    return json.loads((settings_dir / "setup" / "launcher_state.json").read_text(encoding="utf-8"))


def test_the_saved_setting_is_applied_and_kept_on_the_context(world, settings_dir):
    """FR-AL-3: ``[launcher] start_at_login`` is applied and its Result kept on the loop context."""
    settings_file.set_values(settings_file.SECTION_LAUNCHER, {"start_at_login": "false"})

    login_control.apply_setting(world)

    world.fake_apply.assert_called_once_with(False, custom_location=False)
    assert (world.login_enabled, world.login_result) == (False, res.Result(res.APPLIED))


@pytest.mark.parametrize("result, enabled, expected", [
    pytest.param(None, None, (None, None), id="not-applied-yet"),
    pytest.param(res.Result(res.SKIPPED), True, (None, None), id="skipped"),
    pytest.param(res.Result(res.REFUSED, res.NOTE_MOVE_TO_APPLICATIONS), True,
                 (None, res.NOTE_MOVE_TO_APPLICATIONS), id="refused"),
    pytest.param(res.Result(res.UNCHANGED, res.NOTE_TURNED_OFF_WINDOWS), True,
                 (True, res.NOTE_TURNED_OFF_WINDOWS), id="turned-off-by-the-user"),
    pytest.param(res.Result(res.REMOVED), False, (False, None), id="removed"),
])
def test_state_fields_come_from_the_context(world, result, enabled, expected):
    """FR-AL-6: ``start_at_login`` is null when it does not apply or was refused; the note rides along."""
    world.login_result, world.login_enabled = result, enabled
    assert tuple(login_control.state_fields(world).values()) == expected


@pytest.mark.parametrize("click, wanted", [("off", False), ("on", True)])
def test_a_tray_click_is_saved_applied_and_shown(world, settings_dir, click, wanted):
    """FR-AL-6: the tray writes ``on`` or ``off``; the launcher saves the setting, applies it and
    writes the state again, keeping the port and the reason."""
    setup_state.write_launcher_state(ld.RUNNING, port=8080, reason="The worker ended")
    tray_ipc.request_login_start(settings_dir, wanted)

    assert login_control.handle_tray_request(world) is wanted

    assert settings_file.start_at_login() is wanted
    world.fake_apply.assert_called_once_with(wanted, custom_location=False)
    assert not (settings_dir / ".login_start_requested").exists()
    assert _state(settings_dir) == {"state": "RUNNING", "port": 8080, "reason": "The worker ended",
                                    "start_at_login": wanted, "start_at_login_note": None}


def test_no_click_changes_nothing(world, settings_dir):
    """FR-AL-6: with no marker nothing is written or applied."""
    assert login_control.handle_tray_request(world) is None
    world.fake_apply.assert_not_called()


def test_a_setting_that_cannot_be_saved_becomes_the_note(world, settings_dir, mocker):
    """FR-AL-6: an OSError writing the setting is the note; nothing is applied; the old tick stays."""
    setup_state.write_launcher_state(ld.RUNNING, port=8080)
    world.login_enabled, world.login_result = True, res.Result(res.UNCHANGED)
    mocker.patch.object(login_control.settings_file, "update_settings", side_effect=OSError("disk full"))
    tray_ipc.request_login_start(settings_dir, False)

    assert login_control.handle_tray_request(world) is None

    world.fake_apply.assert_not_called()
    state = _state(settings_dir)
    assert state["start_at_login"] is True and "disk full" in state["start_at_login_note"]


def test_a_failed_apply_after_setup_only_is_a_warning_not_an_error(mocker, caplog):
    """FR-AL-3: the setup-only run logs a warning and returns the failed Result; it never raises."""
    mocker.patch.object(login_control.login_start, "apply", side_effect=RuntimeError("boom"))
    assert login_control.apply_after_setup_only().status == res.FAILED
    assert "Could not set start at login: boom" in caplog.text


def test_apply_and_state_errors_never_stop_the_loop(world, settings_dir, mocker):
    """FR-AL-3: an unexpected error in ``apply`` is a failed Result and a warning, and a state file that
    cannot be written after a click is a warning too."""
    world.fake_apply.side_effect = RuntimeError("boom")
    mocker.patch.object(login_control.setup_state, "rewrite_launcher_state", side_effect=OSError("disk"))
    tray_ipc.request_login_start(settings_dir, True)

    login_control.apply_setting(world)
    assert world.login_result.status == res.FAILED
    assert login_control.handle_tray_request(world) is True
    assert world.login_result.status == res.FAILED


@pytest.fixture
def launched(monkeypatch, tmp_path):
    """The real ``prepare_launcher_environment`` on a starting environment without the user's settings
    variables (the launcher's own export lands in ``os.environ``), and a real ``login_start.apply`` on a fake
    Windows registry, frozen. Returns ``(prepare, registry)``."""
    for name in ("SETHLANS_SETTINGS_DIR", "SETHLANS_SETTINGS_FILE", "SETHLANS_LOGIN_START"):
        monkeypatch.setenv(name, "x")  # so monkeypatch restores it, whatever prepare exports
        monkeypatch.delenv(name)
    monkeypatch.setattr(child_env, "_launched_with_custom", False)
    monkeypatch.setattr(child_env, "settings_location", lambda: {
        "SETHLANS_SETTINGS_FILE": str(tmp_path / "sethlans.ini"), "SETHLANS_SETTINGS_DIR": str(tmp_path)})
    registry, real = FakeRegistry(), login_start.apply
    monkeypatch.setattr(login_start, "apply", lambda enabled, **kw: real(
        enabled, platform="win32", registry=registry, program=WIN_PROGRAM, frozen=True, **kw))
    return child_env.prepare_launcher_environment, registry


def test_the_launchers_own_settings_export_does_not_skip_start_at_login(launched):
    """FR-AL-3: the launcher exports SETHLANS_SETTINGS_* for its children; that export used to
    count as a custom settings location, so start at login was never applied."""
    prepare, registry = launched
    prepare()

    assert login_control._apply(True).status == res.APPLIED and registry.writes == 1
    assert login_control._apply(False).status == res.REMOVED


def test_a_settings_location_set_by_the_user_at_launch_still_skips(launched, monkeypatch, tmp_path):
    """FR-AL-3: a SETHLANS_SETTINGS_DIR in the starting environment still means no login entry."""
    prepare, registry = launched
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(tmp_path / "mine"))
    prepare()

    assert login_control._apply(True).status == res.SKIPPED and registry.writes == 0
