# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The container's Caddy listens where ``[server] host`` says (issue #706)."""

import pytest

from launcher import caddy_launcher
from launcher import container_entrypoint as ce


@pytest.fixture
def start(monkeypatch, mocker, tmp_path):
    """Run the entrypoint on a settings file; certificate, manager and Caddy are fakes."""
    monkeypatch.delenv("SETHLANS_MANAGER_HOST", raising=False)
    monkeypatch.setenv(ce.CADDYFILE_PATH_ENV, str(tmp_path / "Caddyfile"))
    ini = tmp_path / "sethlans.ini"
    monkeypatch.setattr(ce, "get_config_file_path", lambda: ini)
    monkeypatch.setattr(ce, "setup_certificates", lambda **_: ("cert.pem", "key.pem", None))
    monkeypatch.setattr(ce, "data_dir_problem", lambda: None)
    monkeypatch.setattr(ce, "install_signal_handlers", lambda stop: None)
    builder = mocker.patch.object(ce, "build_manager_caddy_supervisor")
    manager = mocker.patch.object(ce, "spawn_manager")

    def run(text, entry):
        ini.write_text(text, encoding="utf-8")
        return entry(), builder, manager
    return run


@pytest.mark.parametrize("text, bind", [
    pytest.param("", "", id="unset"),
    pytest.param("[server]\nhost = 127.0.0.1\n", "bind 127.0.0.1", id="loopback"),
])
def test_the_public_site_follows_server_host(start, text, bind):
    """#706: the static Caddyfile gets the same ``bind`` line the launcher's template does."""
    _caddy, builder, _manager = start(text, ce.build_supervisor)
    assert builder.call_args.kwargs["public_bind"] == bind


def test_an_unusable_server_host_stops_the_container(start, caplog):
    """#706: the container ends with the configuration code and names the setting; no manager runs."""
    code, _builder, manager = start("[server]\nhost = manager\n", lambda: ce.main([], ce.StopFlag()))
    assert code == ce.EXIT_CONFIG_ERROR
    assert "[server] host is 'manager'" in caplog.text
    manager.assert_not_called()


@pytest.mark.parametrize("site", [":8080 {\n}\n", ":8080 {\n\t# {$SETHLANS_MANAGER_CADDY_PUBLIC_BIND}\n}\n"],
                         ids=["no-placeholder", "commented-out"])
def test_a_caddyfile_that_ignores_the_limit_stops_the_container(start, monkeypatch, tmp_path, caplog, site):
    """#706: an operator's own Caddyfile without the ``bind`` placeholder never listens wider than ``[server] host``."""
    monkeypatch.setattr(ce, "build_manager_caddy_supervisor", caddy_launcher.build_manager_caddy_supervisor)
    (tmp_path / "Caddyfile").write_text(site, encoding="utf-8")

    code, _builder, manager = start("[server]\nhost = 127.0.0.1\n", lambda: ce.main([], ce.StopFlag()))

    assert code == ce.EXIT_CONFIG_ERROR
    assert "[server] host" in caplog.text and "{$SETHLANS_MANAGER_CADDY_PUBLIC_BIND}" in caplog.text
    manager.assert_not_called()
