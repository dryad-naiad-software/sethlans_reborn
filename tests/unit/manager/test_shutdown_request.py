# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``sethlans_manager.shutdown_request`` and the exit code of ``run_manager`` (#887)."""

import pytest

import run_manager
from sethlans_manager import shutdown_request as sr


@pytest.fixture
def start(mocker, monkeypatch):
    """``start(path)``: a manager started with that request file (``None``: by hand). Threads are only recorded."""
    monkeypatch.setattr(sr, "_asked", False)
    monkeypatch.setattr(sr, "_request_file", None)
    thread = mocker.patch.object(sr.threading, "Thread")

    def _start(path):
        monkeypatch.setenv(sr.REQUEST_FILE_ENV, "" if path is None else str(path))
        sr.take_request_file()
        assert sr.REQUEST_FILE_ENV not in sr.os.environ
        return thread
    return _start


def test_under_the_launcher_it_is_told_once_and_the_code_says_who_asked(start, tmp_path):
    """#887: the code is 14 only after a request; a second request starts no second stop."""
    thread = start(tmp_path / "request")
    assert sr.exit_code() == 0
    stop = object()

    sr.ask(stop)
    sr.ask(stop)

    assert (tmp_path / "request").exists() and sr.exit_code() == 14
    assert thread.call_args.kwargs["args"] == (stop, True) and thread.call_count == 1


def test_a_file_that_cannot_be_written_stops_at_once_with_the_code(start, tmp_path):
    """#887: the launcher then learns it from the exit code."""
    thread = start(tmp_path / "missing" / "request")
    sr.ask(None)
    assert thread.call_args.kwargs["args"] == (None, False) and sr.exit_code() == 14


def test_started_by_hand_it_just_ends_with_0(start):
    """#887: no launcher to tell, and no failure."""
    thread = start(None)
    sr.ask(None)
    assert thread.call_args.kwargs["args"] == (None, False) and sr.exit_code() == 0


class _Time:
    def __init__(self, at=None, then=None):
        self.now, self.at, self.then = 0.0, at, then

    def sleep(self, seconds):
        self.now += seconds
        if self.at is not None and self.now >= self.at:
            self.at = None
            self.then()


@pytest.mark.parametrize("told, removed_at, stopped_at", [
    pytest.param(False, None, 0.5, id="by-hand-after-the-answer"),
    pytest.param(True, 0.1, 0.5, id="the-answer-goes-out-first"),
    pytest.param(True, 20.0, 20.0, id="once-the-launcher-removed-the-file"),
    pytest.param(True, None, 45.0, id="a-launcher-that-does-nothing"),
])
def test_when_the_manager_stops(start, tmp_path, told, removed_at, stopped_at):
    """#887: after the answer, and under the launcher once the worker is gone, but never later than the limit."""
    request = tmp_path / "request"
    start(request)
    request.touch()
    clock = _Time(removed_at, request.unlink)
    stopped = []

    sr._stop_when_due(lambda: stopped.append(clock.now), told, lambda: clock.now, clock.sleep)

    assert stopped == [pytest.approx(stopped_at, abs=0.11)]


@pytest.mark.parametrize("code", [0, 14])
def test_run_manager_ends_with_the_code(mocker, monkeypatch, code):
    """#887: 14 leaves the process as its exit code; any other ordered stop ends as before."""
    monkeypatch.setattr(run_manager.sys, "argv", ["run_manager"])
    mocker.patch.object(run_manager.launcher_watch, "start")
    mocker.patch("sethlans_manager.data_folder_check.require_usable_data_folder")
    mocker.patch("sethlans_manager.migration_runner.run_migrations_subprocess")
    mocker.patch("sethlans_manager.migration_runner.run_collectstatic_subprocess")
    mocker.patch.object(run_manager, "setup_certificates", return_value=("cert", "key", None))
    for name in ("check_cert_expiry_warning", "_prepare_runtime", "_run_first_start", "_launch_waitress"):
        mocker.patch.object(run_manager, name)
    mocker.patch.object(run_manager.shutdown_request, "exit_code", return_value=code)

    if code:
        with pytest.raises(SystemExit) as caught:
            run_manager.main()
        assert caught.value.code == code
    else:
        run_manager.main()
