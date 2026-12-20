# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.public_port``: the one reader of the manager's public port (issue #371)."""

import pytest

from launcher import caddy_wiring, setup_port
from sethlans_manager import bind_config
from shared import public_port


@pytest.fixture
def ini(tmp_path, monkeypatch):
    monkeypatch.delenv("SETHLANS_MANAGER_PORT", raising=False)
    path = tmp_path / "sethlans.ini"
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(path))
    return path


@pytest.mark.parametrize(("env", "body", "expected"), [
    (None, None, 8080),
    (None, "[server]\nport = 9443\n", 9443),
    ("9000", "[server]\nport = 9443\n", 9000),
    ("", "[server]\nport = 9443\n", 9443),
])
def test_env_then_file_then_default(ini, monkeypatch, env, body, expected):
    """#371: SETHLANS_MANAGER_PORT, then [server] port, then 8080; an empty variable is unset."""
    if env is not None:
        monkeypatch.setenv("SETHLANS_MANAGER_PORT", env)
    if body is not None:
        ini.write_text(body, encoding="utf-8")
    assert public_port.manager_public_port() == expected


@pytest.mark.parametrize(("env", "body"), [
    ("eighty", None), ("0", None), ("65536", None),
    (None, "[server]\nport = abc\n"),
])
def test_a_bad_value_is_an_error_on_every_side(ini, monkeypatch, env, body):
    """#371: Caddy's reader and the manager's bind fail the same way on a value that is not a port."""
    if env is not None:
        monkeypatch.setenv("SETHLANS_MANAGER_PORT", env)
    if body is not None:
        ini.write_text(body, encoding="utf-8")
    for read in (caddy_wiring.configured_public_port, bind_config.get_manager_bind):
        with pytest.raises(ValueError, match="not a port number"):
            read()
    assert setup_port.earlier_port() is None  # setup stays tolerant: it only picks a free port


def test_caddy_and_the_manager_agree_when_the_variable_is_set(ini, monkeypatch):
    """#371: with the variable set over a different [server] port, Caddy's port is the manager's."""
    ini.write_text("[server]\nport = 8080\n", encoding="utf-8")
    monkeypatch.setenv("SETHLANS_MANAGER_PORT", "9443")
    assert caddy_wiring.configured_public_port() == int(bind_config.get_manager_bind()[1]) == 9443
