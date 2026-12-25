# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher's and the tray's view of the worker page's port is the worker's own (issue #697).

``worker`` runs a fresh copy of the worker's real ``config`` module over the same environment and
files, so a change of only one side fails here.
"""
import configparser
import importlib.util
import stat
import sys
import traceback

import pytest

from sethlans_worker_agent import config as worker_config
from sethlans_worker_agent.config_store import io as config_store_io
from shared import frozen_paths, loopback_port, worker_config_read

UI_ENV, PUBLIC_ENV = "SETHLANS_WORKER_UI_PORT", "SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT"


class Worker:
    def __init__(self, root, identity, monkeypatch):
        self.agent_dir, self.identity, self.monkeypatch = root / "worker" / "sethlans_worker_agent", identity, monkeypatch
        self.agent_dir.mkdir(parents=True)
        identity.mkdir()
        monkeypatch.setattr(frozen_paths, "get_app_dir", lambda: root)
        self.system_file(None)

    def system_file(self, path):
        for module in (config_store_io, worker_config_read):
            self.monkeypatch.setattr(module, "SYSTEM_CONFIG_PATH", path)

    def files(self, json_text=None, ini_text=None):
        if json_text is not None:
            (self.identity / "config.json").write_text(json_text, encoding="utf-8")
        if ini_text is not None:
            (self.agent_dir.parent / "config.ini").write_text(ini_text, encoding="utf-8")

    def listens_on(self) -> int:
        """The port a worker started now gives its Caddy."""
        spec = importlib.util.spec_from_file_location("_worker_config_copy", worker_config.__file__)
        module = importlib.util.module_from_spec(spec)
        module.__file__ = str(self.agent_dir / "config.py")  # config.ini is looked up from here
        spec.loader.exec_module(module)
        return module.CADDY_PUBLIC_TLS_PORT


@pytest.fixture
def worker(tmp_path, monkeypatch, isolated_worker_identity):
    for name in (UI_ENV, PUBLIC_ENV):
        monkeypatch.delenv(name, raising=False)
    return Worker(tmp_path / "app", isolated_worker_identity, monkeypatch)


@pytest.mark.parametrize(("env", "json_text", "ini_text", "expected"), [
    # Each source, and their order.
    ({}, None, None, 8081),
    ({}, None, "[worker]\nui_port = 9001\n", 9001),
    ({}, '{"worker": {"ui_port": 9002}}', "[worker]\nui_port = 9001\n", 9002),
    ({UI_ENV: "9003"}, '{"worker": {"ui_port": 9002}}', None, 9003),
    ({}, '{"worker": {"ui_port": 9002}}', "[worker]\ncaddy_public_tls_port = 9004\n", 9004),
    ({UI_ENV: "9003"}, '{"worker": {"caddy_public_tls_port": "9005"}}', None, 9005),
    ({PUBLIC_ENV: "9006"}, '{"worker": {"caddy_public_tls_port": 9005}}', None, 9006),
    # A JSON file or value that cannot be used.
    ({}, '{"worker": {"ui_port": 90', "[worker]\nui_port = 9001\n", 9001),
    ({}, '["worker"]', None, 8081),
    ({}, '{"worker": 9002}', "[worker]\nui_port = 9001\n", 9001),
    ({}, '{"worker": {"ui_port": null}}', "[worker]\nui_port = 9001\n", 9001),
    ({}, '{"worker": {"ui_port": Infinity}}', None, 8081),
    # Out of range: the default, not the next source; the TLS port starts at 1024.
    ({}, '{"worker": {"ui_port": 65536}}', "[worker]\nui_port = 9001\n", 8081),
    ({}, '{"worker": {"ui_port": 9002, "caddy_public_tls_port": 1023}}', None, 9002),
    ({UI_ENV: "443"}, None, None, 443),
    ({PUBLIC_ENV: "443"}, '{"worker": {"ui_port": 9002}}', None, 9002),
])
def test_the_port_is_the_one_the_worker_uses(worker, monkeypatch, env, json_text, ini_text, expected):
    """#697: same sources, order and fallbacks as the worker's own config."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    worker.files(json_text, ini_text)
    assert (loopback_port.worker_page_port(), worker.listens_on()) == (expected, expected)


@pytest.mark.parametrize(("ini_text", "message"), [
    ("[worker]\nui_port = abc\n", "ui_port in the worker's config.ini"),
    ("[worker]\ncaddy_public_tls_port = %(x\n", "caddy_public_tls_port in the worker's config.ini"),
    ("ui_port = 9001\n", "config.ini is not a valid settings file"),
])
def test_a_config_ini_the_worker_cannot_start_with_is_an_error(worker, ini_text, message):
    """#697: the worker does not start with it, so there is no port; a ``ValueError`` is what the launcher
    turns into the worker's failure and the tray logs (nothing else may leave the reader)."""
    worker.files(ini_text=ini_text)
    with pytest.raises(ValueError, match=message):
        loopback_port.worker_page_port()
    with pytest.raises((ValueError, configparser.Error)):
        worker.listens_on()


def test_a_broken_config_ini_is_reported_without_its_lines(worker):
    """#697: the launcher logs the error with its traceback, and the file may hold the worker's token."""
    worker.files(ini_text="[manager]\napi_token made-up-token\n")
    with pytest.raises(ValueError) as caught:
        loopback_port.worker_page_port()
    assert "made-up-token" not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("mode", [0o600, 0o644])
def test_the_system_wide_file_is_under_the_users(worker, tmp_path, mode):
    """#697: the system-wide worker.json counts, below config.json, and only when others cannot read it."""
    system = tmp_path / "worker.json"
    system.write_text('{"worker": {"ui_port": 9007, "caddy_public_tls_port": 9008}}', encoding="utf-8")
    system.chmod(mode)
    private = not stat.S_IMODE(system.stat().st_mode) & 0o004  # Windows has no such mode: always refused
    worker.system_file(system)
    expected = 9008 if private else 8081
    assert (loopback_port.worker_page_port(), worker.listens_on()) == (expected, expected)
    worker.files('{"worker": {"caddy_public_tls_port": 9009}}')
    assert (loopback_port.worker_page_port(), worker.listens_on()) == (9009, 9009)


def test_the_config_ini_is_found_where_the_worker_looks(monkeypatch, tmp_path):
    """#697: from source beside the worker's package; installed, the package is in ``_internal``, and
    the launcher or the tray looks from its own folder."""
    assert worker_config_read.legacy_ini_path() == worker_config.config_file_path
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "bin" / "tray_helper" / "run_tray"))
    assert worker_config_read.legacy_ini_path() == tmp_path.resolve() / "bin" / "worker" / "_internal" / "config.ini"
