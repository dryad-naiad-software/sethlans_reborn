# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :func:`launcher.container_entrypoint.main` (#296, #304).

Split from ``test_container_entrypoint.py`` to keep each file under the
300-line limit. Every collaborator of ``main`` is a fake; nothing is
spawned.
"""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest

from launcher import container_entrypoint as ce
from shared.cert_utils import CertificateError


def _fake_caddy():
    caddy = MagicMock()
    caddy.error_event = threading.Event()
    return caddy


# -- main -----------------------------------------------------------------

@pytest.fixture
def main_env(monkeypatch):
    """Patch everything main() touches outside this module."""
    monkeypatch.setattr(ce.logging, "basicConfig", lambda **_k: None)
    monkeypatch.setattr(ce, "install_signal_handlers", lambda _e: None)
    monkeypatch.setattr(ce, "data_dir_problem", lambda: None)
    caddy = _fake_caddy()
    monkeypatch.setattr(ce, "build_supervisor", lambda: caddy)
    spawn = MagicMock(return_value=MagicMock())
    monkeypatch.setattr(ce, "spawn_manager", spawn)
    supervise = MagicMock(return_value=0)
    monkeypatch.setattr(ce, "supervise", supervise)
    monkeypatch.setattr(ce, "ContainerBroadcaster", MagicMock())
    monkeypatch.setattr(ce, "get_config_file_path", lambda: None)
    monkeypatch.setattr(ce, "get_waitress_public_port", lambda _ini: 8090)
    listening = MagicMock(return_value=True)
    monkeypatch.setattr(ce.waitress_ready, "wait_until_listening", listening)
    monkeypatch.setenv(ce.proxy_trust.SECRET_ENV, "a-secret")
    return caddy, spawn, supervise


def test_main_starts_caddy_then_manager_with_args(main_env):
    caddy, spawn, supervise = main_env

    assert ce.main(["--dev"], stop=ce.StopFlag()) == 0
    caddy.start.assert_called_once_with()
    spawn.assert_called_once_with(["--dev"])
    supervise.assert_called_once()


def test_main_clears_stale_params_then_hands_the_broadcaster_to_supervise(main_env, monkeypatch, tmp_path):
    """#416: the broadcaster reads the manager's folder; an old file is gone before the manager starts."""
    _caddy, spawn, supervise = main_env
    order = []
    broadcaster = MagicMock()
    broadcaster.clear_stale_params.side_effect = lambda: order.append("clear")
    spawn.side_effect = lambda _a: order.append("manager") or MagicMock()
    factory = MagicMock(return_value=broadcaster)
    monkeypatch.setattr(ce, "ContainerBroadcaster", factory)
    monkeypatch.setattr(ce, "broadcaster_params_dir", lambda: tmp_path)

    assert ce.main([], stop=ce.StopFlag()) == 0
    factory.assert_called_once_with(tmp_path)
    assert order == ["clear", "manager"]
    assert supervise.call_args.args[3] is broadcaster


@pytest.mark.parametrize("error", [ValueError("bad port"), CertificateError("bad cert")])
def test_main_config_error_exits_2_without_starting(main_env, monkeypatch, error):
    caddy, spawn, _ = main_env

    def _raise():
        raise error

    monkeypatch.setattr(ce, "build_supervisor", _raise)
    assert ce.main([], stop=ce.StopFlag()) == ce.EXIT_CONFIG_ERROR
    caddy.start.assert_not_called()
    spawn.assert_not_called()


def test_main_caddy_start_failure_exits_1_and_stops_the_manager(main_env):
    caddy, spawn, supervise = main_env
    caddy.start.side_effect = RuntimeError("Caddy binary not found")

    assert ce.main([], stop=ce.StopFlag()) == 1
    caddy.stop.assert_called_once()
    supervise.assert_not_called()


def test_main_caddy_starts_only_after_the_manager_listens(main_env):
    """#420: Caddy never starts before the manager's own listener is the manager's own process (no time limit)."""
    caddy, spawn, supervise = main_env
    order = []
    manager = MagicMock()
    spawn.side_effect = lambda _a: order.append("manager") or manager
    ce.waitress_ready.wait_until_listening.side_effect = lambda *a, **k: order.append("listening") or True
    caddy.start.side_effect = lambda: order.append("caddy")

    assert ce.main([], stop=ce.StopFlag()) == 0
    assert order == ["manager", "listening", "caddy"]
    assert ce.waitress_ready.wait_until_listening.call_args.args[:3] == (8090, manager, None)  # no limit


def test_main_a_manager_that_never_listens_never_gets_caddy(main_env):
    """#420: a manager still alive when the wait gives up is stopped (exit 1); Caddy never starts."""
    caddy, spawn, supervise = main_env
    spawn.return_value.poll.return_value = None  # still alive when the wait gave up
    ce.waitress_ready.wait_until_listening.return_value = False

    assert ce.main([], stop=ce.StopFlag()) == 1
    caddy.start.assert_not_called()
    supervise.assert_not_called()
    caddy.stop.assert_called_once()


@pytest.mark.parametrize("code, expected", [(12, 12), (-15, 143)])
def test_main_a_manager_that_ends_before_it_listens_gives_its_own_exit_code(main_env, code, expected):
    """#420: the container exits with the manager's code (12: no admin account), as before Caddy waited."""
    caddy, spawn, _ = main_env
    spawn.return_value.poll.return_value = code
    ce.waitress_ready.wait_until_listening.return_value = False

    assert ce.main([], stop=ce.StopFlag()) == expected
    caddy.start.assert_not_called()


def test_main_stop_signal_during_startup_skips_manager(main_env, monkeypatch):
    caddy, spawn, _ = main_env
    monkeypatch.setattr(ce, "install_signal_handlers", lambda s: setattr(s, "requested", True))

    assert ce.main([], stop=ce.StopFlag()) == 0
    spawn.assert_not_called()
    caddy.start.assert_not_called()


def test_main_manager_spawn_failure_never_starts_caddy(main_env):
    caddy, spawn, _ = main_env
    spawn.side_effect = OSError("no python")

    assert ce.main([], stop=ce.StopFlag()) == 1
    caddy.start.assert_not_called()


@pytest.mark.parametrize("code", [2, 3])
def test_main_data_dir_problem_exits_before_anything(main_env, monkeypatch, caplog, code):
    caddy, spawn, _ = main_env
    built = MagicMock()
    monkeypatch.setattr(ce, "build_supervisor", built)
    monkeypatch.setattr(ce, "data_dir_problem", lambda: (code, "data folder message"))

    assert ce.main([], stop=ce.StopFlag()) == code
    assert "data folder message" in caplog.text
    built.assert_not_called()
    caddy.start.assert_not_called()
    spawn.assert_not_called()


def test_main_checks_data_dir_before_caddy_and_manager(main_env, monkeypatch):
    caddy, spawn, _ = main_env
    order = []
    monkeypatch.setattr(ce, "data_dir_problem", lambda: order.append("data dir"))
    caddy.start.side_effect = lambda: order.append("caddy")
    spawn.side_effect = lambda _a: order.append("manager") or MagicMock()

    assert ce.main([], stop=ce.StopFlag()) == 0
    assert order == ["data dir", "manager", "caddy"]


# -- no setup-complete marker step (issue #304) ------------------------------

def test_main_writes_no_setup_marker(main_env, monkeypatch, tmp_path):
    # The container no longer marks itself set up: workers do not gate
    # on the marker, so main() leaves the data folder alone.
    monkeypatch.setenv("SETHLANS_MANAGER_DATA_DIR", str(tmp_path))

    assert ce.main([], stop=ce.StopFlag()) == 0
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("name", [
    "setup_marker_problem", "source_data_dir", "EXIT_SETUP_MARKER_FAILED",
])
def test_entrypoint_has_no_marker_step(name):
    assert not hasattr(ce, name)


def test_container_setup_marker_module_is_gone():
    import importlib.util

    assert importlib.util.find_spec("launcher.container_setup_marker") is None


def test_main_ignores_an_operator_supplied_proxy_secret(main_env):
    """#420: ``docker run -e SETHLANS_PROXY_SECRET=...`` is never used: the manager and Caddy get a fresh one."""
    _caddy, spawn, _ = main_env
    seen = []
    spawn.side_effect = lambda _a: seen.append(ce.proxy_trust.configured_secret()) or MagicMock()

    assert ce.main([], stop=ce.StopFlag()) == 0
    assert seen[0] and seen[0] != "a-secret"
