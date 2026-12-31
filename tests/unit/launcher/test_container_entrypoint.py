# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.container_entrypoint` (issue #296).

The manager image starts Caddy in front of the manager through this
entrypoint. No Caddy or manager process is spawned here: the Caddy
supervisor and the manager child are fakes, and the real-image boot is
covered by ``tools/manager_boot_smoke.sh`` in CI.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from launcher import container_entrypoint as ce
from shared.cert_utils import generate_self_signed_cert

_PORT_ENV = (
    "SETHLANS_MANAGER_PORT",
    "SETHLANS_TLS_CERT_FILE",
    "SETHLANS_TLS_KEY_FILE",
    "SETHLANS_TLS_DATA_DIR",
    "SETHLANS_MANAGER_CADDYFILE_PATH",
)


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No inherited port / TLS / Caddyfile env; the settings file in tmp_path."""
    for name in _PORT_ENV:
        monkeypatch.delenv(name, raising=False)
    ini = tmp_path / "sethlans.ini"
    monkeypatch.setattr(ce, "get_config_file_path", lambda: ini)
    monkeypatch.setattr(ce, "get_waitress_public_port", lambda _p: 18090)
    monkeypatch.setattr(ce, "get_waitress_internal_port", lambda _p: 18088)
    return ini


@pytest.fixture
def builder(monkeypatch):
    """Record what ``build_supervisor`` hands the Caddy supervisor builder."""
    spy = MagicMock()
    monkeypatch.setattr(ce, "build_manager_caddy_supervisor", spy)
    return spy


def _fake_caddy():
    caddy = MagicMock()
    caddy.error_event = threading.Event()
    return caddy


def _fake_manager(poll_values):
    manager = MagicMock()
    manager.poll.side_effect = list(poll_values) + [None] * 1000
    return manager


# -- resolve_public_port ------------------------------------------------


def test_public_port_env_beats_manager_ini(clean_env, monkeypatch):
    clean_env.write_text("[server]\nport = 9443\n", encoding="utf-8")
    monkeypatch.setenv("SETHLANS_MANAGER_PORT", "9000")
    assert ce.resolve_public_port(clean_env) == 9000


# -- build_supervisor ---------------------------------------------------

def test_build_supervisor_requires_static_caddyfile_env(clean_env):
    with pytest.raises(ValueError, match="SETHLANS_MANAGER_CADDYFILE_PATH"):
        ce.build_supervisor()


def test_build_supervisor_generates_cert_in_tls_data_dir(
    clean_env, builder, monkeypatch, tmp_path,
):
    tls_dir = tmp_path / "data" / "tls"
    caddyfile = tmp_path / "Caddyfile"
    monkeypatch.setenv("SETHLANS_TLS_DATA_DIR", str(tls_dir))
    monkeypatch.setenv("SETHLANS_MANAGER_CADDYFILE_PATH", str(caddyfile))

    assert ce.build_supervisor() is builder.return_value

    assert (tls_dir / "cert.pem").is_file()
    assert (tls_dir / "key.pem").is_file()
    kwargs = builder.call_args.kwargs
    assert kwargs["caddyfile_path"] == caddyfile
    assert kwargs["cert_path"] == tls_dir / "cert.pem"
    assert kwargs["key_path"] == tls_dir / "key.pem"
    assert kwargs["public_tls_port"] == 8080
    assert kwargs["loopback_plaintext_port"] == ce.CADDY_LOOPBACK_PORT
    assert kwargs["waitress_public_port"] == 18090
    assert kwargs["waitress_internal_port"] == 18088


def test_build_supervisor_uses_byo_cert(clean_env, builder, monkeypatch, tmp_path):
    cert = tmp_path / "byo" / "server.crt"
    key = tmp_path / "byo" / "server.key"
    generate_self_signed_cert(cert, key)
    monkeypatch.setenv("SETHLANS_TLS_CERT_FILE", str(cert))
    monkeypatch.setenv("SETHLANS_TLS_KEY_FILE", str(key))
    monkeypatch.setenv("SETHLANS_TLS_DATA_DIR", str(tmp_path / "unused"))
    monkeypatch.setenv("SETHLANS_MANAGER_CADDYFILE_PATH", str(tmp_path / "C"))

    ce.build_supervisor()
    kwargs = builder.call_args.kwargs

    assert kwargs["cert_path"] == cert
    assert kwargs["key_path"] == key
    assert not (tmp_path / "unused").exists()


# -- supervise / stop_all -----------------------------------------------

@pytest.fixture
def fast_poll(monkeypatch):
    """Replace the loop's sleep with a recorder (no real waiting)."""
    sleeps = []
    monkeypatch.setattr(ce, "time", types.SimpleNamespace(sleep=sleeps.append))
    return sleeps


def test_stop_signal_stops_manager_then_caddy_and_exits_0(fast_poll):
    manager, caddy = _fake_manager([None]), _fake_caddy()
    stop = ce.StopFlag()
    stop.requested = True

    assert ce.supervise(manager, caddy, stop) == 0
    manager.terminate.assert_called_once_with()
    caddy.stop.assert_called_once_with(timeout=ce.CADDY_STOP_TIMEOUT)
    manager.wait.assert_called_once_with(timeout=ce.MANAGER_STOP_TIMEOUT)


def test_manager_exit_stops_caddy_and_passes_code_on(fast_poll):
    manager, caddy = _fake_manager([None, 3]), _fake_caddy()

    assert ce.supervise(manager, caddy, ce.StopFlag()) == 3
    caddy.stop.assert_called_once_with(timeout=ce.CADDY_STOP_TIMEOUT)
    manager.terminate.assert_not_called()


def test_manager_killed_by_signal_maps_to_shell_code(fast_poll):
    manager, caddy = _fake_manager([-9]), _fake_caddy()

    assert ce.supervise(manager, caddy, ce.StopFlag()) == 137
    caddy.stop.assert_called_once()


def test_caddy_failure_stops_manager_and_exits_1(fast_poll):
    manager, caddy = _fake_manager([None]), _fake_caddy()
    caddy.error_event.set()

    assert ce.supervise(manager, caddy, ce.StopFlag()) == 1
    manager.terminate.assert_called_once_with()
    caddy.stop.assert_called_once()


def test_signal_during_sleep_is_seen_on_next_pass(monkeypatch):
    manager, caddy = _fake_manager([None]), _fake_caddy()
    stop = ce.StopFlag()

    def _sleep(seconds):
        assert seconds == ce.POLL_SECONDS
        stop.requested = True  # what the signal handler does

    monkeypatch.setattr(ce, "time", types.SimpleNamespace(sleep=_sleep))
    assert ce.supervise(manager, caddy, stop) == 0
    manager.terminate.assert_called_once_with()


@pytest.mark.parametrize("polls, caddy_failed, signalled, code", [
    ([None], False, True, 0),
    ([None, 3], False, False, 3),
    ([None, None], True, False, 1),
])
def test_supervise_polls_and_stops_the_broadcaster(monkeypatch, polls, caddy_failed, signalled, code):
    """#416: announcements start from the wait loop; on every exit they stop after the
    manager's SIGTERM (if it still runs) and before Caddy."""
    manager, caddy = _fake_manager(polls), _fake_caddy()
    order = []
    broadcaster = MagicMock()
    broadcaster.stop.side_effect = lambda: order.append("broadcaster")
    manager.terminate.side_effect = lambda: order.append("manager")
    caddy.stop.side_effect = lambda **_k: order.append("caddy")
    stop = ce.StopFlag()

    def _sleep(_seconds):
        stop.requested = signalled
        if caddy_failed:
            caddy.error_event.set()

    monkeypatch.setattr(ce, "time", types.SimpleNamespace(sleep=_sleep))

    assert ce.supervise(manager, caddy, stop, broadcaster) == code
    broadcaster.poll.assert_called_once_with()
    expected = ["broadcaster", "caddy"] if code == 3 else ["manager", "broadcaster", "caddy"]
    assert order == expected
    assert broadcaster.stop.call_count == 1


def test_stop_all_kills_manager_that_ignores_sigterm():
    manager, caddy = _fake_manager([None]), _fake_caddy()
    manager.wait.side_effect = [
        subprocess.TimeoutExpired("run_manager.py", ce.MANAGER_STOP_TIMEOUT),
        -9,
    ]

    ce.stop_all(manager, caddy)

    manager.terminate.assert_called_once_with()
    manager.kill.assert_called_once_with()
    assert manager.wait.call_count == 2


@pytest.mark.skipif(os.name != "posix", reason="POSIX signal delivery")
def test_stop_all_terminates_then_kills_a_real_child(monkeypatch):
    """#300: a real child that ignores SIGTERM is killed after the stop timeout."""
    monkeypatch.setattr(ce, "MANAGER_STOP_TIMEOUT", 0.1)
    code = ("import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print(flush=True); signal.pause()")
    with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE) as child:
        try:
            child.stdout.readline()  # SIGTERM is ignored from here on
            ce.stop_all(child, _fake_caddy())
            assert child.returncode == -signal.SIGKILL
        finally:
            child.kill()


def test_stop_all_without_manager_only_stops_caddy():
    caddy = _fake_caddy()
    ce.stop_all(None, caddy)
    caddy.stop.assert_called_once_with(timeout=ce.CADDY_STOP_TIMEOUT)


@pytest.mark.parametrize("returncode, expected", [(0, 0), (4, 4), (-15, 143)])
def test_exit_code_for(returncode, expected):
    assert ce.exit_code_for(returncode) == expected


# -- signals and spawning -----------------------------------------------

def test_signal_handlers_set_the_stop_flag(monkeypatch):
    installed = {}
    monkeypatch.setattr(
        ce.signal, "signal",
        lambda signum, handler: installed.__setitem__(signum, handler),
    )
    stop = ce.StopFlag()

    ce.install_signal_handlers(stop)

    assert set(installed) == {ce.signal.SIGTERM, ce.signal.SIGINT}
    assert not stop.requested
    installed[ce.signal.SIGTERM](ce.signal.SIGTERM, None)
    assert stop.requested


def test_spawn_manager_runs_run_manager_with_args(monkeypatch):
    popen = MagicMock()
    monkeypatch.setattr(ce.subprocess, "Popen", popen)

    ce.spawn_manager(["--dev"])

    popen.assert_called_once()
    args, kwargs = popen.call_args
    assert args == ([sys.executable, str(ce.RUN_MANAGER_PY), "--dev"],)
    assert kwargs["cwd"] == str(ce.MANAGER_DIR)
    # #416: the manager inherits the container's env and is not told to
    # skip publishing broadcaster_params.json (it goes to /data).
    # #887: it is told that it runs in a container.
    assert kwargs["env"] == {**os.environ, "SETHLANS_MANAGER_IN_CONTAINER": "1"}
    assert ce.RUN_MANAGER_PY.is_file()
    assert ce.RUN_MANAGER_PY.parent.name == "manager"


def test_module_paths_match_source_layout():
    root = Path(ce.__file__).resolve().parent.parent
    assert ce.PROJECT_ROOT == root
    assert (root / "shared" / "__init__.py").is_file()
    assert (ce.MANAGER_DIR / "sethlans_manager").is_dir()
