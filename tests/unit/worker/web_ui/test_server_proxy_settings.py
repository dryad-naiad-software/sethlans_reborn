# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker page's Waitress believes no forwarded address by itself (issue #561).

``waitress.create_server`` and the server thread are replaced, so no socket
is opened and no thread runs.
"""
import pytest

from sethlans_worker_agent.web_ui import proxy_secret, server


@pytest.fixture
def fresh_server(mocker, monkeypatch):
    """``start_server`` with Waitress and its thread replaced; the secret is forgotten after."""
    monkeypatch.setattr(server.config, 'UI_ENABLED', True)
    monkeypatch.setattr(server, 'is_password_configured', lambda: True)
    monkeypatch.setattr(server, '_server', None)
    monkeypatch.setattr(server, '_server_thread', None)
    mocker.patch.object(server.threading, 'Thread')
    proxy_secret.clear()
    yield mocker.patch.object(server.waitress, 'create_server')
    proxy_secret.clear()


def test_waitress_does_not_rewrite_the_client_address(fresh_server):
    """#561: no ``trusted_proxy`` (any local program could send X-Forwarded-For); the header is left for
    the app, which believes it only with the per-start secret."""
    server.start_server(None, None)

    kwargs = fresh_server.call_args.kwargs
    assert kwargs['host'] == '127.0.0.1'
    assert not any(name.startswith('trusted_proxy') for name in kwargs)
    assert kwargs['clear_untrusted_proxy_headers'] is False


def test_the_secret_exists_only_once_the_upstream_port_is_bound(fresh_server):
    """#561: Caddy is given the secret only for our own listener, so the secret is made after
    ``create_server`` bound the port and never when it failed."""
    seen = []
    fresh_server.side_effect = lambda *a, **k: seen.append(proxy_secret.current()) or object()

    server.start_server(None, None)

    assert seen == [''] and proxy_secret.current() != ''


def test_a_port_that_cannot_be_bound_leaves_no_secret(fresh_server):
    """#561: ``create_server`` raising (the port is taken) means Caddy never gets a secret to send there."""
    fresh_server.side_effect = OSError(98, 'in use')

    with pytest.raises(OSError):
        server.start_server(None, None)

    assert proxy_secret.current() == ''


def test_page_off_means_no_secret(fresh_server, monkeypatch):
    """#561: with the page disabled nothing listens for Caddy, so no secret is made."""
    monkeypatch.setattr(server.config, 'UI_ENABLED', False)

    server.start_server(None, None)

    fresh_server.assert_not_called()
    assert proxy_secret.current() == ''


def test_stopping_the_page_forgets_the_secret(fresh_server, mocker):
    """#561: after the page stops no forwarded address is believed."""
    server.start_server(None, None)
    mocker.patch.object(server, '_drain_and_close')

    server.stop_server()

    assert proxy_secret.current() == ''
