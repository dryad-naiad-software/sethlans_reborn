# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#886: when this machine may render, read and saved as one set through the real config store."""
import json

import pytest

from sethlans_worker_agent import config, config_store, render_rules

FILE = {'idle_detection': {'enabled': False, 'idle_threshold_seconds': 600},
        'scheduling': {'claim_window': {'enabled': True, 'days': ['fri', 'mon'], 'start': '20:00', 'end': '7:00',
                                        'timezone': 'Europe/Berlin'}}}
MINUTES_VARIABLE = 'SETHLANS_IDLE_DETECTION_IDLE_THRESHOLD_SECONDS'


@pytest.fixture
def config_json(worker_home, monkeypatch):
    for name in render_rules._IDLE_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(render_rules, '_rules', None)
    path = worker_home / 'config.json'
    path.write_text(json.dumps(FILE), encoding='utf-8')
    return path


def test_the_environment_comes_before_the_file_and_the_defaults(config_json, monkeypatch):
    """#886: and each value tells where it is from."""
    monkeypatch.setenv(MINUTES_VARIABLE, '1200')
    rules = render_rules.current()
    assert rules.values() == {
        'idle_detection': False, 'idle_minutes': 20, 'hours_enabled': True, 'hours_days': ['mon', 'fri'],
        'hours_from': '20:00', 'hours_to': '07:00', 'hours_override_idle': False}
    assert rules.sources == {
        'idle_detection': 'config_file', 'idle_minutes': 'environment', 'hours_enabled': 'config_file',
        'hours_days': 'config_file', 'hours_from': 'config_file', 'hours_to': 'config_file',
        'hours_override_idle': 'default'}


def test_a_save_is_in_effect_at_once_and_keeps_everything_else(config_json):
    """#886: no restart, for the heartbeat too; the time zone and other sections stay as they are."""
    config_store.set('compute.revision', 7)
    before = render_rules.current()
    saved = render_rules.save({'idle_detection': True, 'idle_minutes': 5, 'hours_to': '06:30', 'hours_from': '20:00'})
    assert render_rules.current() is saved and (saved.idle_enabled, saved.idle_seconds) == (True, 300)
    assert (before.idle_enabled, before.idle_seconds) == (False, 600)
    window = {**FILE['scheduling']['claim_window'], 'end': '06:30'}
    assert config.get_schedule_config() == window
    assert json.loads(config_json.read_text(encoding='utf-8')) == {
        'compute': {'revision': 7}, 'idle_detection': {'enabled': True, 'idle_threshold_seconds': 300},
        'scheduling': {'claim_window': window}}


def test_a_value_from_the_environment_cannot_be_changed_and_nothing_is_saved(config_json, monkeypatch):
    """#886: the same value sent back is no change."""
    monkeypatch.setenv(MINUTES_VARIABLE, '1200')
    with pytest.raises(render_rules.FixedByEnvironment) as refused:
        render_rules.save({'idle_detection': True, 'idle_minutes': 10})
    assert refused.value.names == ('idle_minutes',)
    assert json.loads(config_json.read_text(encoding='utf-8')) == FILE
    assert render_rules.save({'idle_detection': True, 'idle_minutes': 20}).idle_enabled


@pytest.mark.parametrize('window, wanted, text', [
    (None, {'hours_enabled': True}, render_rules.NO_TIMES_TEXT),
    ({'enabled': True, 'start': 8, 'end': '17:00'}, {'hours_days': ['mon']}, render_rules.NO_TIMES_TEXT),
    ({'start': '08:00', 'end': '17:00'}, {'hours_enabled': True, 'hours_to': '08:00'}, render_rules.SAME_TIME_TEXT),
])
def test_hours_without_a_beginning_or_an_end_are_refused(config_json, window, wanted, text):
    """#886: else the machine would render always, or never."""
    config_json.write_text(json.dumps({'scheduling': {'claim_window': window}}), encoding='utf-8')
    before = config_json.read_text(encoding='utf-8')
    with pytest.raises(ValueError) as refused:
        render_rules.save(wanted)
    assert str(refused.value) == text and config_json.read_text(encoding='utf-8') == before


def test_a_file_that_cannot_be_read_changes_nothing(config_json):
    """#886: the last settings stay in effect, and a save does not write over the file."""
    rules = render_rules.current()
    config_json.write_text('{"idle_detection": ', encoding='utf-8')
    assert render_rules.current() is rules
    with pytest.raises(config_store.ConfigReadError):
        render_rules.save({'idle_minutes': 5})
    assert config_json.read_text(encoding='utf-8') == '{"idle_detection": '
