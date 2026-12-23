# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager watches its launcher and stops as on a stop signal (#610)."""

import runpy

import pytest

import run_manager
from sethlans_manager import waitress_launcher
from sethlans_manager.setup_mode import state, submit


def test_launcher_gone_sets_the_stop_signals_event(mocker):
    """#610: the same event the signal handler sets."""
    event = mocker.patch.object(waitress_launcher, "_shutdown_event")

    waitress_launcher.launcher_gone()

    event.set.assert_called_once_with()


def test_the_watch_starts_before_anything_that_can_block(mocker, monkeypatch):
    """#610: before the data folder, the certificates and the migrations, with the manager's limit."""
    monkeypatch.setattr(run_manager.sys, "argv", ["run_manager"])
    start = mocker.patch.object(run_manager.launcher_watch, "start")
    blocked = mocker.patch("sethlans_manager.data_folder_check.require_usable_data_folder", side_effect=SystemExit(13))

    with pytest.raises(SystemExit):
        run_manager.main()

    start.assert_called_once_with(run_manager.launcher_gone, 10.0)
    blocked.assert_called_once_with()


def test_the_settings_file_is_written_under_the_write_lock(mocker):
    """#610: the lock a stop for a gone launcher waits for is held during the write."""
    held = []

    def write(_plan):
        held.append(state.WRITE_LOCK.locked())
        return mocker.Mock(replaced=True, error=None)

    plan = mocker.Mock(worker_apply=None, first_admin=None)
    mocker.patch.object(submit, "validate", return_value=([], plan))
    mocker.patch.object(submit.data_folder, "prepare_data_root")
    mocker.patch.object(submit, "finish_info", return_value={})
    mocker.patch.object(submit, "write_settings", side_effect=write)

    assert submit.apply_answers({}, mocker.Mock(), "host").saved
    assert held == [True]
    assert not state.WRITE_LOCK.locked()


def test_every_end_of_the_manager_clears_what_is_below(mocker, monkeypatch):
    """#610: ``finish`` runs when the program ends, also through an early exit."""
    monkeypatch.setattr(run_manager.sys, "argv", ["run_manager.py"])
    mocker.patch("shared.default_owner.use_token_user_as_default_owner")
    mocker.patch.object(run_manager.launcher_watch, "start")
    finish = mocker.patch.object(run_manager.launcher_watch, "finish")
    mocker.patch("sethlans_manager.data_folder_check.require_usable_data_folder", side_effect=SystemExit(13))

    with pytest.raises(SystemExit) as caught:
        runpy.run_path(str(run_manager.RUN_MANAGER_PY), run_name="__main__")

    assert caught.value.code == 13
    finish.assert_called_once_with()
