# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#886: when this machine renders, read and changed on the worker page.

Real parts: the worker WSGI app with its password check, the config store on a
scratch ``config.json`` and the worker's own idle and hours checks.
"""
import json

import pytest

from sethlans_worker_agent import config_store, hold, idle_detection, render_rules
from sethlans_worker_agent.config_store import io as config_store_io
from sethlans_worker_agent.web_ui import auth, password_hash

from . import _card_pages_harness as pages

VERDICT = hold.verdict  # the shared fixture replaces it in each test
GET, SAVE = '/api/when/', '/api/control/when'
ALWAYS = {'hours_enabled': True, 'hours_from': '00:00', 'hours_to': '00:00'}


@pytest.fixture
def config_json(monkeypatch, tmp_path):
    data = tmp_path / 'worker-data'
    data.mkdir()
    monkeypatch.setenv('SETHLANS_WORKER_DATA_DIR', str(data))
    monkeypatch.setattr(config_store_io, 'SYSTEM_CONFIG_PATH', None)
    for name in render_rules._IDLE_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(render_rules, '_rules', None)
    monkeypatch.setattr(idle_detection, '_headless_result', False)
    monkeypatch.setattr(idle_detection, '_input_known', None)
    monkeypatch.setattr(idle_detection, '_cooldown_until', 0.0)
    monkeypatch.setattr(idle_detection, 'get_seconds_since_last_input', lambda: 300.0)
    monkeypatch.setattr(idle_detection, 'check_gpu_contention', lambda _limit: False)
    monkeypatch.setattr(idle_detection, 'check_cpu_contention', lambda _limit: False)
    config_store.set_many([(auth.HASH_KEY, password_hash.make(pages.PASSWORD))])
    pages.bind_shutdown_event()
    yield data / 'config.json'
    pages.unbind_shutdown_event()


def _save(headers=None, **values):
    return pages.call(SAVE, 'POST', values, pages.bearer() if headers is None else headers)


def _shown():
    return pages.call(GET, headers=pages.bearer())


def test_a_save_changes_the_next_decision_without_a_restart(config_json):
    """The last input was 5 minutes ago."""
    assert VERDICT() == hold.IN_USE
    status, answer = _save(idle_minutes=4)
    assert status == '200 OK' and VERDICT() is None
    assert answer['settings']['idle_minutes'] == {'value': 4, 'source': 'config_file', 'can_change': True}
    assert _shown() == ('200 OK', answer)
    assert answer['state'] == {'code': 'open', 'text': "Renders when nobody has used this computer for 4 minutes"}
    _save(idle_minutes=30)
    assert VERDICT() == hold.IN_USE
    _save(hours_override_idle=True, **ALWAYS)
    assert VERDICT() is None


def test_a_refused_save_writes_nothing(config_json, monkeypatch):
    monkeypatch.setenv('SETHLANS_IDLE_DETECTION_ENABLED', 'true')
    before = config_json.read_bytes()
    assert _save({}, idle_minutes=4)[0] == '401 Unauthorized'
    assert _save(idle_minutes=0)[0] == '400 Bad Request'
    assert _save(idle_minutes=4, hours_enabled=True) == (
        '400 Bad Request', {'error': render_rules.NO_TIMES_TEXT})
    assert _save(idle_minutes=4, idle_detection=False) == ('409 Conflict', {
        'error': "Nothing was saved: idle detection can only be changed in the environment variables of this worker."})
    assert config_json.read_bytes() == before
    assert _shown()[1]['settings']['idle_detection'] == {
        'value': True, 'source': 'environment', 'can_change': False}


def test_a_config_file_that_cannot_be_written_is_a_plain_503(config_json, monkeypatch):
    def full(*_args):
        raise OSError(28, 'No space left on device')
    monkeypatch.setattr(config_store, 'atomic_write', full)
    status, answer = _save(idle_minutes=4)
    assert status == '503 Service Unavailable' and 'space' not in answer['error']
    assert _shown()[1]['settings']['idle_minutes']['value'] == 15


def test_saves_at_the_same_time_lose_nothing(config_json):
    """Two people save different settings here while the graphics card settings are written."""
    results = pages.run_together([
        lambda: _save(idle_minutes=4),
        lambda: _save(hours_days=['sat'], **ALWAYS),
        lambda: config_store.set('compute.revision', 7),
    ])
    assert [results[0][0], results[1][0]] == ['200 OK', '200 OK']
    stored = json.loads(config_json.read_text(encoding='utf-8'))
    assert (stored['idle_detection'], stored['compute']) == ({'idle_threshold_seconds': 240}, {'revision': 7})
    assert stored['scheduling']['claim_window'] == {'enabled': True, 'start': '00:00', 'end': '00:00', 'days': ['sat']}
