# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #389: the manager's announced address (``runtime_init._advertised_ip``).

The ``advertised_ip`` setting (``SETHLANS_ENROLLMENT_ADVERTISED_IP`` or
``[enrollment] advertised_ip``) wins; otherwise the LAN address from
``shared.lan_address``; otherwise the bind host, with a warning.
Issue #706: a manager limited by ``[server] host`` announces that address, or nothing.
"""
import pytest

from sethlans_manager import runtime_init


def test_env_override_wins_without_detection(mocker, monkeypatch, tmp_path):
    monkeypatch.setenv("SETHLANS_ENROLLMENT_ADVERTISED_IP", "203.0.113.7")
    detect = mocker.patch.object(runtime_init, "primary_ipv4", return_value="192.0.2.10")
    config = runtime_init.get_enrollment_config(tmp_path / "missing.ini")
    assert runtime_init._advertised_ip(config, "0.0.0.0") == "203.0.113.7"
    detect.assert_not_called()


def test_detected_lan_address_used_without_override(mocker):
    mocker.patch.object(runtime_init, "primary_ipv4", return_value="192.0.2.10")
    assert runtime_init._advertised_ip({"advertised_ip": None}, "0.0.0.0") == "192.0.2.10"


@pytest.mark.parametrize("host, announced", [
    pytest.param("192.0.2.77", "192.0.2.77", id="one-address"),
    pytest.param("127.0.0.1", None, id="loopback-only"),
    pytest.param("2001:db8::5", None, id="ipv6-cannot-be-announced"),
])
def test_a_limited_manager_announces_only_an_address_that_answers(mocker, host, announced):
    """#706: workers are never sent to an address the manager does not listen on; an ``advertised_ip`` still wins."""
    mocker.patch.object(runtime_init, "primary_ipv4", return_value="192.0.2.10")
    assert runtime_init._advertised_ip({}, host) == announced
    assert runtime_init._advertised_ip({"advertised_ip": "203.0.113.7"}, host) == "203.0.113.7"


def test_nothing_detected_falls_back_to_bind_host_with_warning(mocker):
    mocker.patch.object(runtime_init, "primary_ipv4", return_value=None)
    warning = mocker.patch.object(runtime_init.logger, "warning")
    assert runtime_init._advertised_ip({}, "0.0.0.0") == "0.0.0.0"
    warning.assert_called_once()
    assert "SETHLANS_ENROLLMENT_ADVERTISED_IP" in warning.call_args[0][0]
