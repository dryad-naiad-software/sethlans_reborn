# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Unit tests for the Phase 6 dev hot-reload watchdog wrapper.

Covers:
* Debounce tests live in ``test_dev_watchdog_debounce.py``.
* Parent/child env wiring: parent sets ``SETHLANS_DEV_MODE`` and
  ``SETHLANS_DEV_IS_PARENT``; child env drops ``IS_PARENT``, keeps
  ``DEV_MODE``.
* ``--dev`` stripped from child argv.
* Path filter: ``.py`` triggers a restart; ``.txt`` and
  ``__pycache__/*.pyc`` do not.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from sethlans_manager import dev_watchdog
from sethlans_manager import dev_watchdog_handler as dwh


class TestShouldTriggerRestart:

    def test_python_file_triggers(self):
        assert dwh._should_trigger_restart("/repo/manager/views.py") is True

    def test_txt_file_does_not_trigger(self):
        assert dwh._should_trigger_restart("/repo/manager/readme.txt") is False

    def test_pycache_pyc_does_not_trigger(self):
        path = "/repo/manager/__pycache__/foo.cpython-314.pyc"
        assert dwh._should_trigger_restart(path) is False

    def test_ignored_dirs_do_not_trigger(self):
        for path in (
            "/repo/.venv/lib/site-packages/foo.py",
            "/repo/.git/hooks/post-commit.py",
            "/repo/node_modules/pkg/run.py",
        ):
            assert dwh._should_trigger_restart(path) is False

    def test_empty_path_does_not_trigger(self):
        assert dwh._should_trigger_restart("") is False


class TestBuildChildEnv:

    def test_strips_is_parent_keeps_dev_mode(self):
        parent = {
            "PATH": "/usr/bin",
            "SETHLANS_DEV_MODE": "1",
            "SETHLANS_DEV_IS_PARENT": "1",
        }
        env = dev_watchdog._build_child_env(parent_env=parent)
        assert env["PATH"] == "/usr/bin"
        assert env["SETHLANS_DEV_MODE"] == "1"
        assert "SETHLANS_DEV_IS_PARENT" not in env

    def test_adds_dev_mode_if_missing(self):
        env = dev_watchdog._build_child_env(parent_env={"PATH": "/usr/bin"})
        assert env["SETHLANS_DEV_MODE"] == "1"
        assert "SETHLANS_DEV_IS_PARENT" not in env


class TestStripDevFlag:

    def test_removes_first_dev_occurrence(self):
        assert dev_watchdog._strip_dev_flag(
            ["--dev", "--verbose"],
        ) == ["--verbose"]

    def test_no_op_when_absent(self):
        assert dev_watchdog._strip_dev_flag(
            ["--verbose", "--port", "8080"],
        ) == ["--verbose", "--port", "8080"]

    def test_removes_only_first(self):
        # Defensive — should never happen, but keep the contract clear.
        assert dev_watchdog._strip_dev_flag(
            ["--dev", "--dev"],
        ) == ["--dev"]


class TestRunDevWatchdogParentEnv:

    def test_parent_sets_dev_mode_and_is_parent(self, mocker, monkeypatch):
        """The parent process sets BOTH markers in its own ``os.environ``
        before spawning. Child env construction is tested separately."""
        # setenv first so monkeypatch removes the markers afterwards.
        for name in ("SETHLANS_DEV_MODE", "SETHLANS_DEV_IS_PARENT"):
            monkeypatch.setenv(name, "0")
            monkeypatch.delenv(name)

        # Stub everything that would start real threads / subprocesses.
        fake_obs = mocker.MagicMock()
        mocker.patch.object(
            dev_watchdog, "_start_observer", return_value=fake_obs,
        )
        mocker.patch.object(
            dev_watchdog, "_install_parent_signal_handlers",
        )
        supervisor_cls = mocker.patch.object(
            dev_watchdog, "_ChildSupervisor",
        )
        fake_supervisor = supervisor_cls.return_value
        fake_supervisor.wait_for_unexpected_exit.return_value = 0

        rc = dev_watchdog.run_dev_watchdog(
            server_script=Path(__file__),
            argv=["--dev"],
        )

        assert rc == 0
        assert os.environ["SETHLANS_DEV_MODE"] == "1"
        assert os.environ["SETHLANS_DEV_IS_PARENT"] == "1"
        fake_supervisor.spawn.assert_called_once()


class TestChildSupervisorSpawn:

    def test_spawn_passes_scrubbed_env_and_strips_dev(
        self, mocker, monkeypatch, tmp_path,
    ):
        """``spawn`` must call Popen with an env dict that contains
        ``SETHLANS_DEV_MODE=1`` and omits ``SETHLANS_DEV_IS_PARENT``."""
        monkeypatch.setenv("SETHLANS_DEV_MODE", "1")
        monkeypatch.setenv("SETHLANS_DEV_IS_PARENT", "1")

        popen_mock = mocker.patch.object(
            dev_watchdog.subprocess, "Popen",
        )
        import threading
        supervisor = dev_watchdog._ChildSupervisor(
            server_script=tmp_path / "run_manager.py",
            child_argv=["--extra"],  # parent already stripped --dev
            shutdown_event=threading.Event(),
        )
        supervisor.spawn()
        popen_mock.assert_called_once()
        kwargs = popen_mock.call_args.kwargs
        env = kwargs["env"]
        assert env["SETHLANS_DEV_MODE"] == "1"
        assert "SETHLANS_DEV_IS_PARENT" not in env
        cmd = popen_mock.call_args.args[0]
        assert "--dev" not in cmd
        assert "--extra" in cmd

    def test_stop_graceful_then_kill_on_timeout(
        self, mocker, tmp_path,
    ):
        """``stop`` signals first, waits up to ``timeout`` seconds,
        and only kills the process tree if the child does not exit."""
        import threading
        import subprocess as real_subprocess
        stop_signal = mocker.patch.object(dev_watchdog, "send_stop_signal")
        kill_tree = mocker.patch.object(dev_watchdog, "kill_process_tree")
        proc = mocker.MagicMock()
        proc.wait.side_effect = [
            real_subprocess.TimeoutExpired(cmd="x", timeout=5.0),
            -9,
        ]
        supervisor = dev_watchdog._ChildSupervisor(
            server_script=tmp_path / "run_manager.py",
            child_argv=[],
            shutdown_event=threading.Event(),
        )
        supervisor._proc = proc

        rc = supervisor.stop(timeout=0.01)
        stop_signal.assert_called_once_with(proc)
        kill_tree.assert_called_once_with(proc)
        assert rc == -9


class TestEventHandlerFilter:
    """Event filter wired to the debouncer (#584: no fixed sleeps)."""

    @pytest.fixture
    def wired(self):
        fired_event = threading.Event()
        restarter = dwh._DebouncedRestarter(
            callback=fired_event.set,
            debounce_seconds=0.05,
        )
        handler = dwh._make_event_handler(restarter)
        yield restarter, handler, fired_event
        restarter.cancel()

    @staticmethod
    def _event(mocker, src_path, is_directory=False):
        evt = mocker.MagicMock()
        evt.is_directory = is_directory
        evt.src_path = src_path
        evt.dest_path = ""
        return evt

    def test_py_modification_triggers(self, mocker, wired):
        _, handler, fired_event = wired
        handler.on_modified(self._event(mocker, "/repo/manager/views.py"))
        assert fired_event.wait(5)

    @pytest.mark.parametrize("path, is_directory", [
        ("/repo/manager/notes.txt", False),
        ("/repo/manager/__pycache__/foo.cpython-314.pyc", False),
        ("/repo/manager/newdir", True),
    ])
    def test_ignored_event_never_arms_debouncer(
        self, mocker, wired, path, is_directory,
    ):
        restarter, handler, fired_event = wired
        schedule = mocker.spy(restarter, "schedule")
        handler.on_modified(self._event(mocker, path, is_directory))
        schedule.assert_not_called()
        assert restarter._timer is None
        assert not fired_event.is_set()


def test_a_dev_child_inherits_no_launcher_pid():
    """#610: dev mode watches no launcher."""
    env = dev_watchdog._build_child_env(parent_env={"SETHLANS_LAUNCHER_PID": "42"})

    assert "SETHLANS_LAUNCHER_PID" not in env
