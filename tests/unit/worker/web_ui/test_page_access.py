# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Who sees what on the worker page: a visitor from the network without the page password gets nothing that names the
machine, its work or its owner; the password, or a request proven to come from this computer, shows everything."""
import json

import pytest

from sethlans_worker_agent import blender_executor, hardware_detection, job_processor
from sethlans_worker_agent.web_ui import access, auth, cards_cache, proxy_secret, status, wsgi_app
from shared import proxy_trust
from shared.tray import worker_state
from tests.unit.worker._wsgi_helpers import StartResponseRecorder, drain, make_environ

LAN = '192.0.2.7'
DETAILS = ('/api/cards/', '/api/cards', '/api/when/', '/api/when')
SECRETS = ('Secret scene', 'Saved: shot', 'machine-name', 'farm.example', 'Card of the owner')


@pytest.fixture(autouse=True)
def secret():
    """The page's per-start secret, as ``start_server`` makes it."""
    yield proxy_secret.start_new()
    proxy_secret.clear()


@pytest.fixture
def busy_machine(monkeypatch):
    """A machine with one running job, whose names must not get out."""
    job = {'job_id': 7, 'name': 'Secret scene'}
    monkeypatch.setattr(job_processor, 'get_active_jobs_snapshot', lambda: {7: dict(job)})
    monkeypatch.setattr(job_processor, 'get_recent_jobs_snapshot', lambda: [dict(job)])
    monkeypatch.setattr(blender_executor, 'get_last_output_line', lambda _job: 'Saved: shot')
    monkeypatch.setattr(status, 'HOSTNAME', 'machine-name')
    monkeypatch.setattr(status.config, 'MANAGER_API_URL', 'https://farm.example/api/')
    cards = [{'name': 'Card of the owner', 'type': 'GPU'}]
    monkeypatch.setattr(status, 'get_gpu_device_details', lambda wait: cards)
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', cards)
    monkeypatch.setattr(status.tool_manager_instance, 'scan_for_local_blenders', lambda: [])


def headers_of(secret, forwarded, host='localhost:8081'):
    return {proxy_trust.SECRET_HEADER: secret, 'X-Forwarded-For': forwarded, 'Host': host}


def get(path, headers=None):
    recorder = StartResponseRecorder()
    answer = drain(wsgi_app.app({**make_environ(path, headers=headers), 'REMOTE_ADDR': '127.0.0.1'}, recorder))
    return recorder.status_code, json.loads(answer)


@pytest.mark.parametrize('forwarded, host', [
    ('127.0.0.1', '127.0.0.1:8081'), ('127.0.0.1', 'localhost:8081'), ('::1', '[::1]:8081'),
    ('::ffff:127.0.0.1', 'LOCALHOST'),
])
def test_a_request_through_our_caddy_from_loopback_is_this_computer(secret, forwarded, host):
    """The tray and a browser on this computer see everything without a password."""
    assert access.from_this_computer(make_environ('/', headers=headers_of(secret, forwarded, host)))


@pytest.mark.parametrize('change', [
    {'X-Forwarded-For': LAN},
    {'X-Forwarded-For': '2001:db8::7'},
    {'X-Forwarded-For': f'127.0.0.1, {LAN}'},  # a list the visitor began himself
    {'X-Forwarded-For': ''},  # no address from Caddy: the socket's own loopback address must not count
    {'X-Forwarded-For': 'localhost'},
    {proxy_trust.SECRET_HEADER: 'guessed'},
    {proxy_trust.SECRET_HEADER: ''},
    {'Host': 'elsewhere.example:8081'},  # a name of somebody else that points at this computer
    {'Host': ''},
    {'Host': '[::1'},
])
def test_anything_not_proven_is_another_computer(secret, change):
    """A visitor from the network can never look local."""
    headers = {**headers_of(secret, '127.0.0.1'), **change}
    assert not access.from_this_computer({**make_environ('/', headers=headers), 'REMOTE_ADDR': '127.0.0.1'})


def test_without_a_secret_of_this_start_nobody_is_local():
    """A Caddy left over from an earlier start passes visitors on with no secret or an old one."""
    old = proxy_secret.current()
    proxy_secret.clear()
    for presented in ('', old):
        assert not access.from_this_computer(make_environ('/', headers=headers_of(presented, '127.0.0.1')))


def test_a_visitor_without_the_password_gets_only_the_harmless_part(secret, page_password, busy_machine):
    """Exactly these keys, so a new one never gets out by itself, and they are all the tray reads."""
    code, answer = get('/api/status', headers_of(secret, LAN))

    assert code == 200 and answer['locked'] is True and answer['rendering'] == 1
    assert set(answer) == {'locked', 'worker', 'rendering'}
    assert set(answer['worker']) == {'boot_id', 'registration_status', 'paused', 'manager_answers',
                                     'password_configured', 'manager_state', 'manager_state_text'}
    assert not [text for text in SECRETS if text in json.dumps(answer)]
    assert worker_state.state_from(answer) == worker_state.RENDERING


@pytest.mark.parametrize('visitor', ['password', 'this computer'])
def test_the_password_or_this_computer_shows_everything(secret, page_password, busy_machine, visitor):
    """The open page keeps all it had; the harmless part is in it too."""
    headers = headers_of(secret, LAN if visitor == 'password' else '::1')
    if visitor == 'password':
        headers['Authorization'] = f'Bearer {page_password}'
    code, answer = get('/api/status', headers)

    assert code == 200 and answer['locked'] is False and answer['rendering'] == 1
    assert [text for text in SECRETS if text not in json.dumps(answer)] == []
    assert worker_state.state_from(answer) == worker_state.RENDERING


def test_cards_and_hours_need_the_password_from_another_computer(secret, page_password, monkeypatch):
    """Refused before anything is read."""
    monkeypatch.setattr(cards_cache, 'cached_probe', lambda: pytest.fail('read for a visitor without the password'))
    for path in DETAILS:
        assert get(path, headers_of(secret, LAN)) == (401, {'error': access.PASSWORD_NEEDED_TEXT})


def test_only_a_wrong_password_counts_against_the_limit(secret, page_password):
    """A page left open asks every 5 s without a password; guesses are limited here as for the actions."""
    visitor = headers_of(secret, LAN)
    wrong = {**visitor, 'Authorization': 'Bearer wrong'}
    assert {get('/api/status', visitor)[0] for _ in range(12)} == {200}
    assert [get('/api/status', wrong)[0] for _ in range(11)] == [401] * 10 + [429]
    assert get('/api/when/', {**visitor, 'Authorization': f'Bearer {page_password}'})[0] == 429
    assert get('/api/status', visitor)[0] == 200


def test_with_no_password_set_another_computer_still_gets_only_the_harmless_part(secret, monkeypatch, busy_machine):
    """No password set opens nothing, whatever is sent as one."""
    monkeypatch.setattr(auth, 'current_hash', lambda: None)
    for extra in ({}, {'Authorization': 'Bearer anything'}):
        code, answer = get('/api/status', {**headers_of(secret, LAN), **extra})
        assert code == 200 and answer['locked'] is True and answer['worker']['password_configured'] is False
    assert get('/api/cards/', {**headers_of(secret, LAN), 'Authorization': 'Bearer anything'})[0] == 403
