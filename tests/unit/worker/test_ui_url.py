# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker page address sent in each heartbeat names the port the page listens on (#701)."""
import pytest

from sethlans_worker_agent import config, system_monitor


@pytest.fixture
def ui_settings(monkeypatch):
    monkeypatch.setattr(config, 'UI_ENABLED', True)
    monkeypatch.setattr(config, 'UI_BIND_ADDRESS', '192.0.2.10')
    monkeypatch.setattr(config, 'UI_PORT', 8081)
    monkeypatch.setattr(config, 'CADDY_PUBLIC_TLS_PORT', 8081)


def test_the_address_uses_the_public_tls_port_when_it_is_set_separately(ui_settings, monkeypatch):
    monkeypatch.setattr(config, 'CADDY_PUBLIC_TLS_PORT', 9443)

    assert system_monitor._get_ui_url() == 'https://192.0.2.10:9443'


def test_the_address_is_unchanged_when_the_ports_are_the_same(ui_settings):
    assert system_monitor._get_ui_url() == 'https://192.0.2.10:8081'


def test_there_is_no_address_while_the_page_is_off(ui_settings, monkeypatch):
    monkeypatch.setattr(config, 'UI_ENABLED', False)

    assert system_monitor._get_ui_url() is None
