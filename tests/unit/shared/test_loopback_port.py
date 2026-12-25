# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.loopback_port``: the readers the manager, the launcher and the tray share (issue #356)."""

import pytest

from sethlans_manager import waitress_config
from shared import loopback_port

_INTERNAL_ENVS = loopback_port.INTERNAL_PORT_ENVS


@pytest.fixture
def ini(tmp_path, monkeypatch):
    for name in (*_INTERNAL_ENVS, *loopback_port.WORKER_PORT_ENVS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SETHLANS_WORKER_DATA_DIR", str(tmp_path / "worker"))
    return tmp_path / "sethlans.ini"


@pytest.mark.parametrize(("env", "body", "expected"), [
    ({}, None, 8088),
    ({"SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL": "7001"}, "[server]\nloopback_port = 9102\n", 7001),
    ({"SETHLANS_MANAGER_LOOPBACK_PORT": "7002", "SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL": "7001"}, None, 7002),
    ({"SETHLANS_MANAGER_LOOPBACK_PORT": "abc"}, "[server]\nloopback_port = 9102\n", 9102),
    ({}, "[server]\nwaitress_loopback_port_internal = 9101\nloopback_port = 9102\n", 9101),
    ({"SETHLANS_MANAGER_LOOPBACK_PORT": ""}, "[server]\nloopback_port = 9102\n", 9102),
    ({"SETHLANS_MANAGER_LOOPBACK_PORT": "0"}, None, 8088),
    ({"SETHLANS_MANAGER_LOOPBACK_PORT": "70000"}, None, 8088),
    ({"SETHLANS_MANAGER_LOOPBACK_PORT": "abc"}, None, 8088),
    ({}, "[server]\nloopback_port = 0\n", 8088),
    ({}, "[server]\nloopback_port = 65536\n", 8088),
    ({}, "[server]\nloopback_port = abc\n", 8088),
    ({}, "[server]\nloopback_port =\n", 8088),
])
def test_internal_port_sources(ini, monkeypatch, env, body, expected):
    """#356: env names (legacy first), then the file keys, else 8088; a bad value is skipped;
    the manager's own resolver."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    if body is not None:
        ini.write_text(body, encoding="utf-8")
    assert loopback_port.internal_port(ini) == waitress_config.get_waitress_internal_port(ini) == expected


@pytest.mark.parametrize(("env", "expected"), [
    ({}, 8081),
    ({"SETHLANS_WORKER_UI_PORT": "9001"}, 9001),
    ({"SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT": "9002", "SETHLANS_WORKER_UI_PORT": "9001"}, 9002),
])
def test_worker_page_port_sources(ini, monkeypatch, env, expected):
    """#356: the worker's public TLS port variable, then its UI port variable, else 8081."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert loopback_port.worker_page_port() == expected


def test_worker_page_port_bad_value_is_an_error(ini, monkeypatch):
    """#356: a value that is not a port number is an error, as in the launcher's health check."""
    monkeypatch.setenv("SETHLANS_WORKER_UI_PORT", "x")
    with pytest.raises(ValueError, match="SETHLANS_WORKER_UI_PORT"):
        loopback_port.worker_page_port()
