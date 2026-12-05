# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""A failed E2E ``setup_class`` cleans up after itself (#457).

pytest does not call ``teardown_class`` when ``setup_class`` raises, so the
core harness must remove its temp folder and stop what it started.
"""

import tempfile
from pathlib import Path
from unittest import mock

import pytest

from tests.e2e import core_workflows_harness as harness
from tests.e2e import manager_process


class _Boom(RuntimeError):
    pass


@pytest.fixture
def stub_boot(monkeypatch, tmp_path):
    """Stub the boot steps up to the first process start; record kills.

    Temp folders are made under ``tmp_path`` so a failed assertion never
    leaves one in the system temp directory.
    """
    real_mkdtemp = tempfile.mkdtemp
    monkeypatch.setattr(
        harness.tempfile, "mkdtemp",
        lambda prefix="": real_mkdtemp(prefix=prefix, dir=tmp_path))
    monkeypatch.setattr(harness, "find_free_port", lambda: 1)
    monkeypatch.setattr(harness, "generate_secrets", lambda: {
        "enrollment_key": "k", "secret_key": "s"})
    monkeypatch.setattr(harness, "build_manager_env", lambda *a, **k: {})
    monkeypatch.setattr(harness, "build_worker_env", lambda *a, **k: {})
    monkeypatch.setattr(harness.blender_cache, "prepare", lambda env: None)
    monkeypatch.setattr(harness.blender_cache, "save", lambda env: None)
    monkeypatch.setattr(harness, "setup_database", lambda env: None)
    killed = []
    monkeypatch.setattr(harness, "kill_process_tree",
                        lambda proc: killed.append(proc) or ("", ""))
    return killed


def _fresh_harness():
    class H(harness.CoreWorkflowsHarness):
        pass
    return H


def test_failure_before_any_process_removes_temp_dir(stub_boot, monkeypatch):
    """#457: the manager start fails; the temp folder must be gone."""
    def fail(env, port):
        raise _Boom("manager start failed")
    monkeypatch.setattr(harness, "start_manager", fail)
    cls = _fresh_harness()
    with pytest.raises(_Boom):
        cls.setup_class()
    assert not Path(cls.temp_dir).exists()
    assert stub_boot == []


def test_failure_after_manager_start_stops_manager(stub_boot, monkeypatch):
    """#457: a later step fails; the started manager is stopped, error kept."""
    proc = mock.Mock(name="manager_proc")
    monkeypatch.setattr(harness, "start_manager", lambda env, port: proc)

    def fail(*a, **k):
        raise _Boom("manager never came up")
    monkeypatch.setattr(harness, "wait_for_manager", fail)
    cls = _fresh_harness()
    with pytest.raises(_Boom):
        cls.setup_class()
    assert stub_boot == [proc]
    assert not Path(cls.temp_dir).exists()


def test_cleanup_failure_does_not_hide_original_error(stub_boot, monkeypatch):
    """#457: if the clean-up itself raises, the original error still surfaces."""
    def fail(env, port):
        raise _Boom("original")
    monkeypatch.setattr(harness, "start_manager", fail)
    cls = _fresh_harness()
    monkeypatch.setattr(cls, "teardown_class",
                        classmethod(lambda c: 1 / 0))
    with pytest.raises(_Boom, match="original"):
        cls.setup_class()


def test_subclass_without_manager_env_tears_down_cleanly(stub_boot):
    """#457: a subclass that never sets manager_env (a skip before start)
    must tear down without an AttributeError."""
    class Sub(harness.CoreWorkflowsHarness):
        pass
    Sub.temp_dir = Path(tempfile.mkdtemp(prefix='sub_'))
    Sub.teardown_class()
    assert not Sub.temp_dir.exists()
    assert stub_boot == []


def test_worker_stop_failure_still_stops_manager_and_removes_dir(
        stub_boot):
    """#457: a raise while stopping the worker must not skip the rest."""
    class Sub(harness.CoreWorkflowsHarness):
        pass
    Sub.temp_dir = Path(tempfile.mkdtemp(prefix='sub_'))
    Sub.worker_proc = mock.Mock(name="worker")
    Sub.manager_proc = mock.Mock(name="manager")

    def kill(proc):
        if proc is Sub.worker_proc:
            raise _Boom("worker stop failed")
        stub_boot.append(proc)
        return "", ""
    with mock.patch.object(harness, "kill_process_tree", kill):
        with pytest.raises(_Boom):
            Sub.teardown_class()
    assert stub_boot == [Sub.manager_proc]
    assert not Sub.temp_dir.exists()


def test_waitress_wait_failure_stops_started_manager(tmp_path, monkeypatch):
    """#457: start_manager must stop Waitress when its wait times out."""
    proc = mock.Mock(name="waitress", pid=1)
    killed = []
    monkeypatch.setattr(manager_process, "_resolve_manager_data_dir",
                        lambda env: (tmp_path, tmp_path / "c", tmp_path / "k"))
    monkeypatch.setattr(manager_process, "open_log_files",
                        lambda name: (mock.Mock(), mock.Mock()))
    monkeypatch.setattr(manager_process.subprocess, "Popen",
                        lambda *a, **k: proc)
    monkeypatch.setattr(manager_process, "kill_process_tree",
                        lambda p: killed.append(p))

    def timeout(port, p):
        raise _Boom("waitress timed out")
    monkeypatch.setattr(manager_process, "wait_for_waitress_plaintext",
                        timeout)
    with pytest.raises(_Boom):
        manager_process.start_manager({}, 8080)
    assert killed == [proc]
