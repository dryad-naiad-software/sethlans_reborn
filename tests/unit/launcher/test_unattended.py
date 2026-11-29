# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.unattended` (FR-UA-5, FR-IN-1; 8c review item 4).

The child itself is ``test_unattended_child``; the lock refused is the integration test
``test_unattended_integration``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from launcher import unattended
from launcher.account_check import SYSTEM_REFUSED
from launcher.unattended_child import Outcome

SAVED = Outcome(0, {"ok": True, "mode": "manager", "errors": []})


@pytest.fixture
def child(mocker):
    mocker.patch.object(unattended, "system_refusal", return_value=None)
    return mocker.patch.object(unattended, "run_child", return_value=SAVED)


def _result(tmp_path):
    return json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))


def test_saved_runs_the_child_in_the_locked_folder_and_writes_its_result(child, tmp_path):
    """FR-UA-5: the child runs with the logs of the folder ``take_lock`` gave; its result is the file's."""
    outcome = unattended.run("a.ini", str(tmp_path / "r.json"), {"SETHLANS_SETUP_X": "1"}, lambda: tmp_path / "s")

    child.assert_called_once_with(Path.cwd() / "a.ini", {"SETHLANS_SETUP_X": "1"}, tmp_path / "s" / "logs")
    assert outcome == SAVED and _result(tmp_path) == SAVED.result


def test_system_is_refused_before_the_lock_with_the_result_file(child, mocker, tmp_path):
    """FR-IN-1: SYSTEM is refused; the settings folder is not even made."""
    mocker.patch.object(unattended, "system_refusal", return_value=SYSTEM_REFUSED)
    take_lock = mocker.Mock()

    assert unattended.run("a.ini", str(tmp_path / "r.json"), {}, take_lock).code == 2

    assert _result(tmp_path)["errors"] == [SYSTEM_REFUSED]
    take_lock.assert_not_called()
    child.assert_not_called()


def test_a_result_file_that_cannot_be_created_runs_nothing(child, mocker, tmp_path):
    """FR-UA-5: the result file comes first; a refused one changes nothing (exit 2)."""
    (tmp_path / "r.json").write_bytes(b"theirs")
    take_lock = mocker.Mock()

    assert unattended.run("a.ini", str(tmp_path / "r.json"), {}, take_lock).code == 2

    take_lock.assert_not_called()
    child.assert_not_called()


@pytest.mark.parametrize("raised", [RuntimeError("bug"), KeyboardInterrupt()], ids=["error", "ctrl-c-outside-window"])
def test_the_result_file_always_gets_a_failure_result(child, tmp_path, raised):
    """8c review item 4: an unexpected error is exit 2 with a failure result; a Ctrl+C outside
    the child's window still leaves a failure result in the file, never an empty file."""
    child.side_effect = raised

    if isinstance(raised, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            unattended.run("a.ini", str(tmp_path / "r.json"), {}, lambda: tmp_path)
    else:
        assert unattended.run("a.ini", str(tmp_path / "r.json"), {}, lambda: tmp_path).code == 2

    assert _result(tmp_path) == unattended.failed_result(unattended.UNFORESEEN)
