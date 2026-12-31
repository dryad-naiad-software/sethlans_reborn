# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#886: what the worker page says about when this machine renders, and what it accepts."""
import json
from datetime import datetime

import pytest

from sethlans_worker_agent import idle_detection, worker_pause
from sethlans_worker_agent.idle_detection import schedule
from sethlans_worker_agent.render_rules import KEYS, RenderRules
from sethlans_worker_agent.web_ui import when_view

NIGHT = {'enabled': True, 'start': '20:00', 'end': '07:00'}
WORK_DAYS = ['mon', 'tue', 'wed', 'thu', 'fri']


@pytest.fixture
def machine(mocker):
    """A machine with a desktop whose last input is known; it is Friday, 12:00."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 2, 12, 0, tzinfo=tz)

    mocker.patch.object(schedule, 'datetime', Clock)
    mocker.patch.object(idle_detection, '_headless_result', False)
    mocker.patch.object(idle_detection, '_input_known', None)
    return mocker.patch.object(idle_detection, 'get_seconds_since_last_input', return_value=3.0)


def _view(**rules):
    return when_view.view(RenderRules(sources=dict.fromkeys(KEYS, 'default'), **rules))


@pytest.mark.parametrize('rules, rule, state', [
    ({'idle_enabled': False}, "Renders at any time", None),
    ({'idle_seconds': 600}, "Renders when nobody has used this computer for 10 minutes", None),
    ({'idle_seconds': 90}, "Renders when nobody has used this computer for 90 seconds", None),
    ({'idle_enabled': False, 'window': NIGHT}, "Only from 20:00 to 07:00", "Outside its hours until 20:00"),
    ({'idle_seconds': 60, 'window': {**NIGHT, 'days': WORK_DAYS, 'start': '09:00', 'end': '17:00'}},
     "Only from 09:00 to 17:00, Monday to Friday, when nobody has used this computer for 1 minute", None),
    ({'window': {**NIGHT, 'days': ['sat'], 'overrides_idle_detection': True}},
     "Only from 20:00 to 07:00, Saturday, even while somebody uses this computer", "Outside its hours until tomorrow 20:00"),
    ({'idle_enabled': False, 'window': {**NIGHT, 'days': ['mon', 'tue', 'fri'], 'start': '08:00', 'end': '11:00'}},
     "Only from 08:00 to 11:00, Monday, Tuesday and Friday", "Outside its hours until Monday 08:00"),
    ({'idle_enabled': False, 'window': {**NIGHT, 'days': ['fri'], 'start': '08:00', 'end': '11:00'}},
     "Only from 08:00 to 11:00, Friday", "Outside its hours until Friday 08:00"),
    ({'idle_enabled': False, 'window': {'enabled': True, 'days': ['sat', 'sun'], 'start': '08:00', 'end': '08:00'}},
     "Only Saturday and Sunday, all day", "Outside its hours until tomorrow 00:00"),
    ({'idle_seconds': 60, 'window': {'enabled': True, 'start': '00:00', 'end': '00:00'}},
     "All day, every day, when nobody has used this computer for 1 minute", None),
])
def test_the_rule_and_the_state_in_plain_words(machine, rules, rule, state):
    answer = _view(**rules)
    assert (answer['rule'], answer['state']) == (
        rule, {'code': 'outside_hours', 'text': state} if state else {'code': 'open', 'text': rule})


def test_a_machine_paused_by_hand_says_so_and_keeps_its_rule(machine):
    worker_pause._event.set()
    answer = _view(idle_enabled=False)
    assert answer['state'] == {'code': 'paused', 'text': "Paused until somebody resumes it"}
    assert answer['rule'] == "Renders at any time"


@pytest.mark.parametrize('headless, note', [(True, when_view.NO_DESKTOP_TEXT), (False, when_view.NO_INPUT_TIME_TEXT)])
def test_a_machine_that_cannot_tell_whether_it_is_used_explains_it(machine, mocker, headless, note):
    """The worker takes jobs without waiting there."""
    mocker.patch.object(idle_detection, '_headless_result', headless)
    machine.return_value = None
    answer = _view()
    assert (answer['desktop'], answer['input_time_known'], answer['idle_note']) == (not headless, False, note)
    assert answer['rule'] == "Renders at any time" and answer['settings']['idle_detection']['value'] is True


def test_the_answer_does_not_tell_whether_somebody_is_there(machine):
    """Anybody on the network may ask, and as often as they like: the system is not asked each time."""
    here = _view()
    machine.return_value = 90000.0
    assert _view() == here and machine.call_count == 1


def test_hours_that_cannot_be_read_are_not_kept_and_the_page_says_so(machine):
    answer = _view(idle_enabled=False, window={'enabled': True, 'start': 8, 'end': '17:00', 'timezone': 5, 'days': 3})
    assert answer['hours_note'] == when_view.BAD_TIMES_TEXT and answer['rule'] == "Renders at any time"
    assert answer['settings']['hours_from']['value'] is None


def test_a_time_zone_that_cannot_be_used_is_named(machine, mocker):
    """#888: the hours were silently in the computer's own time."""
    mocker.patch.object(schedule, 'ZoneInfo', side_effect=schedule.ZoneInfoNotFoundError)
    answer = _view(idle_enabled=False, window={**NIGHT, 'timezone': 'Europe/Berlin'})
    assert answer['hours_note'] == when_view.BAD_ZONE_TEXT.format('Europe/Berlin')
    assert answer['timezone'] is None and answer['rule'] == "Only from 20:00 to 07:00"


@pytest.mark.parametrize('body', [
    b'', b'[]', b'{}', b'{"idle_minutes": 5', {'idle_minutes': 5, 'timezone': 'local'},
    {'idle_minutes': 0}, {'idle_minutes': 1441}, {'idle_minutes': 5.0}, {'idle_minutes': '5'}, {'idle_minutes': True},
    {'idle_detection': 1}, {'hours_enabled': None}, {'hours_override_idle': 'true'},
    {'hours_from': '24:00'}, {'hours_to': '7:00'}, {'hours_to': '07:00\n'}, {'hours_from': 8},
    {'hours_days': []}, {'hours_days': ['mon', 'mon']}, {'hours_days': ['Mon']}, {'hours_days': [['mon']]},
    {'hours_days': 'mon'}, {'idle_detection': True, 'hours_from': 'x'},
])
def test_a_body_that_is_not_exactly_right_is_refused(body):
    with pytest.raises(ValueError):
        when_view.parse_body(body if isinstance(body, bytes) else json.dumps(body).encode())


def test_the_days_are_saved_monday_first():
    assert when_view.parse_body(b'{"hours_days": ["sun", "mon"], "idle_minutes": 1440}') == {
        'hours_days': ['mon', 'sun'], 'idle_minutes': 1440}
