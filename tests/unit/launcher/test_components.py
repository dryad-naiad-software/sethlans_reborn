# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.components` (FR-LN-6, FR-LN-7)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from launcher import components
from shared import owner_only_acl, start_failure
from shared.launcher_names import LAUNCHER_PID_ENV
from shared.manager_shutdown import REQUEST_FILE_ENV

LOG = ("logs", "manager-start.log")
WATCH = {LAUNCHER_PID_ENV: str(os.getpid())}  # #610


@pytest.mark.parametrize("start, args, extra", [
    pytest.param(lambda tmp: components.start_setup_mode(8081), ["--setup"],
                 {"SETHLANS_SETUP_PORT": "8081", **WATCH}, id="setup-mode"),
    pytest.param(lambda tmp: components.start_manager(tmp.joinpath(*LOG)), [],
                 {"SETHLANS_CONSOLE_LOG_LEVEL": "WARNING", **WATCH}, id="manager"),
    pytest.param(lambda tmp: components.start_worker(tmp / "w.log"), [], {"SETHLANS_WORKER_UI_ENABLED": "true", **WATCH},
                 id="worker"),
    pytest.param(lambda tmp: components.start_tray("s"), [], {"SETHLANS_TRAY_IPC_SECRET": "s", **WATCH}, id="tray"),
    pytest.param(lambda tmp: components.start_unattended_setup(Path("/a.ini"), {"SETHLANS_SETUP_X": "1"},
                                                               tmp / "u.log"),
                 ["--setup", "--answers", str(Path("/a.ini"))], {"SETHLANS_SETUP_X": "1"}, id="unattended-setup"),
])
def test_every_child_gets_child_env_with_its_own_extra(mocker, tmp_path, start, args, extra):
    """FR-LN-7: each child's environment is ``child_env`` (the scrub, tested in
    ``test_child_env``) plus only its own extra: the setup port for setup mode,
    the console log level for the manager (F5), the UI flag for the worker,
    the IPC secret for the tray alone, the setup values for unattended setup alone.
    #610: the launcher's PID goes to the four children that watch it, not to unattended setup."""
    mocker.patch.object(components, "find_component_exe", return_value=tmp_path / "run_x.py")
    mocker.patch.object(components, "is_frozen", return_value=False)
    mocker.patch.object(components.child_stop, "USE_STOP_FILE", False)  # the stop file: test_child_stop
    env = mocker.patch.object(components, "child_env", return_value={"FROM_CHILD_ENV": "1"})
    popen = mocker.patch.object(components.subprocess, "Popen")

    start(tmp_path)

    passed = dict(env.call_args.args[0])
    passed.pop(start_failure.REASON_FILE_ENV, None)  # #359, tested below
    request_file = passed.pop(REQUEST_FILE_ENV, None)  # #887: the manager alone, in the owner-only folder of its log
    assert (request_file is not None) is ("SETHLANS_CONSOLE_LOG_LEVEL" in extra)
    assert request_file is None or Path(request_file).parent == tmp_path / LOG[0]
    env.assert_called_once()
    assert passed == extra
    assert popen.call_args.kwargs["env"] == {"FROM_CHILD_ENV": "1"}
    assert popen.call_args.args[0] == [sys.executable, str(tmp_path / "run_x.py"), *args]


def test_manager_stderr_is_a_new_owner_only_file_not_a_pipe(mocker, tmp_path):
    """FR-LN-6, F5 and issue #204: the manager's stderr is ``manager-start.log``,
    new on each start, owner-only from birth in an owner-only folder; never a
    pipe; the launcher's own handle is closed once the child has it."""
    log = tmp_path.joinpath(*LOG)
    log.parent.mkdir()
    log.write_bytes(b"[ERROR] an earlier start\n")
    mocker.patch.object(components, "find_component_exe", return_value=tmp_path / "run_manager.py")
    popen = mocker.patch.object(components.subprocess, "Popen")

    components.start_manager(log)

    stderr = popen.call_args.kwargs["stderr"]
    assert stderr is not subprocess.PIPE
    assert Path(stderr.name) == log
    assert stderr.closed
    assert log.read_bytes() == b""
    assert owner_only_acl.verify_owner_only(log)


@pytest.mark.parametrize("content, expected", [
    pytest.param({"reason": "database error: x"}, "database error: x", id="reported"),
    pytest.param({"reason": "bad\x1b[31m\tcolour\n[ERROR] two"}, "bad [31m colour [ERROR] two", id="one-clean-line"),
    pytest.param({"reason": "   "}, None, id="blank"),
    pytest.param({"reason": 7}, None, id="not-text"),
    pytest.param(["reason"], None, id="not-an-object"),
    pytest.param(b'{"reason": "cut', None, id="garbled"),
    pytest.param(b'{"reason": "' + b"y" * start_failure.MAX_BYTES + b'"}', None, id="too-big"),
    pytest.param(None, None, id="no-file"),
])
def test_failure_reason_comes_from_the_reason_file_only(tmp_path, content, expected):
    """#359, FR-LN-6: the reason is what the child wrote in its reason file, as one clean line;
    anything else is the exit code. An ``[ERROR]`` line in the start log is never the reason."""
    log = tmp_path / "manager-start.log"
    log.write_bytes(b"[ERROR] forged by a logged value\n")
    if content is not None:
        data = content if isinstance(content, bytes) else json.dumps(content).encode()
        components.reason_path(log).write_bytes(data)

    assert components.failure_reason(log, 11) == (expected or "The manager stopped with exit code 11")


def test_each_start_drops_the_old_reason_and_names_the_file_to_the_child(mocker, tmp_path):
    """#359: an earlier start's reason never explains a later failure, and the child is told
    which file to write."""
    log = tmp_path.joinpath(*LOG)
    reason = components.reason_path(log)
    reason.parent.mkdir()
    reason.write_bytes(b'{"reason": "an earlier start"}')
    mocker.patch.object(components, "find_component_exe", return_value=tmp_path / "run_manager.py")
    popen = mocker.patch.object(components.subprocess, "Popen")

    components.start_manager(log)

    assert not reason.exists()
    assert popen.call_args.kwargs["env"][start_failure.REASON_FILE_ENV] == str(reason)


def test_tray_keeps_the_launcher_console_others_discard_output(mocker, tmp_path):
    """Issue #204: long-running children never get a pipe nobody drains; the
    tray inherits the launcher's console."""
    mocker.patch.object(components, "find_component_exe", return_value=tmp_path / "run_x.py")
    popen = mocker.patch.object(components.subprocess, "Popen")

    components.start_tray("s")
    tray = popen.call_args.kwargs

    assert (tray["stdout"], tray["stderr"]) == (None, None)
    assert tray["env"]["SETHLANS_TRAY_IPC_SECRET"] == "s"


def test_worker_start_passes_its_stderr_file_on(mocker, tmp_path):
    """#489, FR-LN-6: the worker's stderr is the given start log, made by ``start_component``
    (new, owner-only, a file; tested with the manager's)."""
    start = mocker.patch.object(components, "start_component")

    components.start_worker(tmp_path / "worker-start.log")

    assert start.call_args.kwargs["stderr_path"] == tmp_path / "worker-start.log"


def test_unattended_setup_pipes_stdout_for_its_result_line(mocker, tmp_path):
    """FR-UA-5: unattended setup's one JSON result line comes back on a stdout pipe (read to
    the end by ``launcher.unattended``); no stdin; stderr is its own owner-only file."""
    mocker.patch.object(components, "find_component_exe", return_value=tmp_path / "run_manager.py")
    popen = mocker.patch.object(components.subprocess, "Popen")

    components.start_unattended_setup(tmp_path / "a.ini", {}, tmp_path / "logs" / "unattended-start.log")

    kwargs = popen.call_args.kwargs
    assert (kwargs["stdout"], kwargs["stdin"]) == (subprocess.PIPE, subprocess.DEVNULL)
    assert Path(kwargs["stderr"].name) == tmp_path / "logs" / "unattended-start.log"


def test_setup_mode_gets_the_proxy_secret_and_the_worker_does_not(mocker, tmp_path, monkeypatch):
    """#561: setup mode believes a forwarded client address only with Caddy's secret, so it is
    passed to it (as the manager's is, #420); the worker is not given it."""
    from shared import proxy_trust

    monkeypatch.setenv(proxy_trust.SECRET_ENV, "per-start")
    start = mocker.patch.object(components, "start_component")

    components.start_setup_mode(8083, tmp_path / "s.log")
    components.start_worker(tmp_path / "w.log")

    assert start.call_args_list[0].args[2] == {
        components.SETUP_PORT_ENV: "8083", proxy_trust.SECRET_ENV: "per-start", **WATCH}
    assert proxy_trust.SECRET_ENV not in start.call_args_list[1].kwargs["extra_env"]
