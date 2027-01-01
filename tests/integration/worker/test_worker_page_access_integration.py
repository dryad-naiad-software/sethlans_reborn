# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"This same computer" on the worker page, through the real Caddy with the worker's own Caddyfile.

Only the real Caddy shows what address it reports for a visitor and what it
does with headers the visitor made up. Skips without the Caddy binary.
"""
import contextlib
import http.client
import json
import os
import ssl
import subprocess
import time

import pytest

from sethlans_worker_agent import config
from sethlans_worker_agent.caddy_template import render_worker_caddyfile
from sethlans_worker_agent.web_ui import proxy_secret
from shared import proxy_trust
from tests.integration.manager.setup_mode.caddy_front import (
    caddy_binary_or_skip, client_context, lan_address, make_cert)
from tests.integration.manager.setup_mode.caddy_ports import spare_ports, start_with_new_ports

READY_TIMEOUT_S = 30.0


class _Caddy:
    """The worker's Caddy in front of the served page."""

    def __init__(self, binary, folder):
        self.binary, self.folder = binary, folder
        self.cert, self.key = make_cert(folder)

    def start(self):
        upstream = config.WAITRESS_UPSTREAM_PORT
        self.port, self.loopback_port = spare_ports(2, {upstream})
        caddyfile = self.folder / 'Caddyfile'
        caddyfile.write_text(render_worker_caddyfile(
            public_tls_port=self.port, loopback_plaintext_port=self.loopback_port, waitress_upstream_port=upstream,
            cert_path=self.cert, key_path=self.key, worker_data_dir=self.folder), encoding='utf-8', newline='\n')
        home = str(self.folder / 'caddy-home')
        env = {**os.environ, 'APPDATA': home, 'XDG_CONFIG_HOME': home, 'XDG_DATA_HOME': home,
               proxy_trust.SECRET_ENV: proxy_secret.current()}
        log = self.folder / 'caddy.log'
        with open(log, 'wb') as out:
            self.proc = subprocess.Popen(  # nosec B603 - fixed argv
                [str(self.binary), 'run', '--config', str(caddyfile), '--adapter', 'caddyfile'],
                env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        deadline = time.monotonic() + READY_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f'Caddy exited\n{log.read_text(errors="replace")}')
            with contextlib.suppress(OSError, http.client.HTTPException):
                if self.get('127.0.0.1', '/api/health/')[0] == 200:
                    return self
            time.sleep(0.1)
        self.stop()
        raise TimeoutError('Caddy did not answer')

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)

    def get(self, address, path, headers=None):
        """GET over HTTPS; ``address`` is the one connected to, so also the one Caddy sees on this computer."""
        connection = http.client.HTTPSConnection(address, self.port, timeout=10, context=self.context())
        return self._answer(connection, path, headers)

    def get_plain(self, path):
        """GET over the plain HTTP listener Caddy keeps on loopback."""
        return self._answer(http.client.HTTPConnection('127.0.0.1', self.loopback_port, timeout=10), path, None)

    def context(self):
        context = client_context(self.cert)
        context.check_hostname = False  # the certificate does not name ::1
        assert context.verify_mode == ssl.CERT_REQUIRED
        return context

    @staticmethod
    def _answer(connection, path, headers):
        try:
            connection.request('GET', path, headers=headers or {})
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()


@pytest.fixture
def caddy(web_ui_served, tmp_path):
    front = _Caddy(caddy_binary_or_skip(), tmp_path)
    start_with_new_ports(front.start)
    yield front
    front.stop()


def test_a_browser_on_this_computer_needs_no_password(caddy):
    """IPv4 and IPv6 loopback through the real Caddy, as the tray asks."""
    assert caddy.get('127.0.0.1', '/api/status')[1]['locked'] is False
    assert caddy.get('127.0.0.1', '/api/when/')[0] == 200
    try:
        status, answer = caddy.get('::1', '/api/status')
    except OSError:
        pytest.skip('no IPv6 loopback on this computer')
    assert (status, answer['locked']) == (200, False)


def test_a_visitor_from_the_network_cannot_look_local(caddy, web_ui_served):
    """Whatever headers it makes up; the page password opens the page."""
    address = lan_address()
    if address is None:
        pytest.skip('no network address on this computer')
    made_up = {'X-Forwarded-For': '127.0.0.1', 'Forwarded': 'for=127.0.0.1', 'X-Real-IP': '127.0.0.1',
               'Host': 'localhost', proxy_trust.SECRET_HEADER: 'guess'}
    for headers in ({}, {'Host': 'localhost'}, made_up):
        status, answer = caddy.get(address, '/api/status', headers)
        assert status == 200 and answer['locked'] is True and 'active_jobs' not in answer
        assert caddy.get(address, '/api/when/', headers)[0] == 401
    bearer = {'Authorization': f"Bearer {web_ui_served['token']}"}
    assert caddy.get(address, '/api/status', bearer)[1]['locked'] is False


def test_the_plain_listener_gives_no_proof(caddy):
    """Caddy's loopback HTTP listener sends no secret, so nothing behind it counts as proven."""
    assert caddy.get_plain('/api/status')[1]['locked'] is True
