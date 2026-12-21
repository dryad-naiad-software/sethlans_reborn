# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker's Caddy gets the page's per-start secret, and nothing else does (issue #561)."""
import os

import pytest

from sethlans_worker_agent import agent_caddy
from sethlans_worker_agent.agent_caddy import CADDYFILE_PATH_ENV
from sethlans_worker_agent.caddy_template import render_worker_caddyfile
from sethlans_worker_agent.web_ui import proxy_secret
from shared import proxy_trust
from shared.caddy_supervisor import supervisor as sup_mod
from tests.unit.worker._caddy_supervisor_helpers import FakeProc, make_supervisor, make_worker_tree


@pytest.fixture(autouse=True)
def _no_secret_left():
    proxy_secret.clear()
    yield
    proxy_secret.clear()


@pytest.fixture
def built(mocker, tmp_path):
    mocker.patch.object(agent_caddy, 'get_identity_dir', return_value=str(tmp_path))
    mocker.patch.object(agent_caddy, 'get_caddy_path', return_value=str(tmp_path / 'caddy'))
    return lambda: agent_caddy.build_caddy_supervisor(tmp_path / 'c.pem', tmp_path / 'k.pem')


def test_caddy_gets_the_secret_of_the_bound_page(built):
    """#561: the supervisor spawns Caddy with the page's secret in Caddy's own environment."""
    secret = proxy_secret.start_new()

    assert built()._extra_env == {proxy_trust.SECRET_ENV: secret}


def test_caddy_gets_an_empty_secret_when_the_page_is_not_bound(built):
    """#561: with no page of ours listening Caddy has no secret to send to whatever listens there."""
    assert built()._extra_env == {proxy_trust.SECRET_ENV: ''}


@pytest.mark.parametrize('external', [False, True])
def test_the_spawned_caddy_environment_has_the_secret_in_both_branches(
        mocker, monkeypatch, tmp_path, external):
    """#561: the native and the Docker (external Caddyfile) branch both put it in Caddy's env, and it
    is not put in the worker's own environment (Blender and Unreal inherit that)."""
    tree = make_worker_tree(tmp_path)
    if external:
        static = tmp_path / 'static_Caddyfile'
        static.write_text('# static\n')
        monkeypatch.setenv(CADDYFILE_PATH_ENV, str(static))
    else:
        monkeypatch.delenv(CADDYFILE_PATH_ENV, raising=False)
    monkeypatch.delenv(proxy_trust.SECRET_ENV, raising=False)
    sv = make_supervisor(tree)
    sv._extra_env = {proxy_trust.SECRET_ENV: 'per-start'}
    popen = mocker.patch.object(sup_mod._proc.subprocess, 'Popen', return_value=FakeProc())

    sv.start()
    try:
        assert popen.call_args.kwargs['env'][proxy_trust.SECRET_ENV] == 'per-start'
        assert proxy_trust.SECRET_ENV not in os.environ  # the worker's own env (Blender, Unreal) stays clean
    finally:
        sv.stop(timeout=0.1)


def test_public_vhost_sets_the_proxy_secret_from_caddys_environment(tmp_path):
    """#561: ``header_up`` replaces a client's own copy; the value is a runtime placeholder, never written."""
    text = render_worker_caddyfile(
        public_tls_port=8081, loopback_plaintext_port=8082, waitress_upstream_port=9081,
        cert_path=tmp_path / 'c.pem', key_path=tmp_path / 'k.pem', worker_data_dir=tmp_path)

    line = 'header_up X-Sethlans-Proxy-Secret "{env.SETHLANS_PROXY_SECRET}"'
    assert text.count(line) == 1
    assert line in text.split('# Loopback plaintext vhost')[0]
