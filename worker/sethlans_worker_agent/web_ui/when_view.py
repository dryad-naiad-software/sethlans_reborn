# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the worker page shows and accepts for when this machine renders (issue #886).

``view()`` is the answer of ``GET /api/when/``, for somebody with the page
password or on this same computer. It gives the rules and never whether
somebody is at the computer.
``parse_body()`` checks the body of ``POST /api/control/when``.
"""
import json
import re
from typing import Any, Dict, Tuple

from sethlans_worker_agent import idle_detection, job_processor
from sethlans_worker_agent.idle_detection import schedule
from sethlans_worker_agent.render_rules import ENVIRONMENT, KEYS, RenderRules

MAX_MINUTES = 1440

NO_DESKTOP_TEXT = "This computer has no desktop, so it does not wait until nobody uses it."
NO_INPUT_TIME_TEXT = ("This system does not tell when the keyboard or mouse was last used, "
                      "so this computer does not wait until nobody uses it.")
BAD_TIMES_TEXT = "The hours in the config file cannot be read, so this computer does not keep to them."
BAD_ZONE_TEXT = "The time zone {} of the hours cannot be used on this computer, so the hours are in its own time."

_DAY_KEYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
_DAY_WORDS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
_TIME = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')


# ---- The request ----

def _is_days(value) -> bool:
    return (isinstance(value, list) and bool(value) and all(isinstance(day, str) and day in _DAY_KEYS for day in value)
            and len(set(value)) == len(value))


def _is_time(value) -> bool:
    return isinstance(value, str) and _TIME.fullmatch(value) is not None


def _is_minutes(value) -> bool:
    return type(value) is int and 1 <= value <= MAX_MINUTES


def _is_switch(value) -> bool:
    return isinstance(value, bool)


_SWITCH_RULE = "{} must be true or false."
_TIME_RULE = "{} must be a time from 00:00 to 23:59, as in 07:30."
_CHECKS = {
    'idle_detection': (_is_switch, _SWITCH_RULE),
    'idle_minutes': (_is_minutes, "{} must be a whole number from 1 to %d." % MAX_MINUTES),
    'hours_enabled': (_is_switch, _SWITCH_RULE),
    'hours_days': (_is_days, "{} must be a list of one or more of mon, tue, wed, thu, fri, sat and sun, each once."),
    'hours_from': (_is_time, _TIME_RULE),
    'hours_to': (_is_time, _TIME_RULE),
    'hours_override_idle': (_is_switch, _SWITCH_RULE),
}


def parse_body(body: bytes) -> Dict[str, Any]:
    """The values to save; ``ValueError`` with one plain sentence for anything that is not exactly right."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or not data or not set(data) <= set(_CHECKS):
        raise ValueError(f"The request must be a JSON object with one or more of {', '.join(_CHECKS)} and nothing else.")
    for name, value in data.items():
        is_valid, rule = _CHECKS[name]
        if not is_valid(value):
            raise ValueError(rule.format(name))
    if 'hours_days' in data:
        data['hours_days'] = [day for day in _DAY_KEYS if day in data['hours_days']]
    return data


# ---- The answer ----

def _duration(seconds: int) -> str:
    count, unit = (seconds // 60, 'minute') if seconds % 60 == 0 else (seconds, 'second')
    return f"{count} {unit}{'' if count == 1 else 's'}"


def _days_text(days) -> str:
    """"Monday to Friday", or "" when every day counts."""
    words = [_DAY_WORDS[_DAY_KEYS.index(day)] for day in days]
    if len(words) == len(_DAY_KEYS):
        return ''
    if words == list(_DAY_WORDS[:5]):
        return 'Monday to Friday'
    return f"{', '.join(words[:-1])} and {words[-1]}" if len(words) > 1 else words[0]


def _zone_text(rules: RenderRules) -> str:
    zone = schedule.timezone_name(rules.window)
    return f" ({zone} time)" if zone else ''


def _hours_text(rules: RenderRules, values: Dict[str, Any]) -> str:
    days, zone = _days_text(values['hours_days']), _zone_text(rules)
    if values['hours_from'] == values['hours_to']:
        return f"Only {days}, all day{zone}" if days else f"All day, every day{zone}"
    text = f"Only from {values['hours_from']} to {values['hours_to']}{zone}"
    return f"{text}, {days}" if days else text


def _rule_text(rules: RenderRules, waits: bool) -> str:
    """The rule in one sentence; ``waits``: this computer waits until nobody uses it."""
    values = rules.values()
    free = f"when nobody has used this computer for {_duration(rules.idle_seconds)}"
    if not values['hours_enabled'] or _hours_unreadable(values):
        return f"Renders {free}" if waits else "Renders at any time"
    text = _hours_text(rules, values)
    if not waits:
        return text
    return text + (", even while somebody uses this computer" if values['hours_override_idle'] else f", {free}")


def _opening_text(rules: RenderRules, opening: Tuple[int, int, str]) -> str:
    ahead, weekday, time = opening
    day = '' if ahead == 0 else 'tomorrow ' if ahead == 1 else f'{_DAY_WORDS[weekday]} '
    return f"Outside its hours until {day}{time}{_zone_text(rules)}"


def _state(rules: RenderRules, rule: str) -> Dict[str, str]:
    if job_processor.is_paused():
        return {'code': 'paused', 'text': "Paused until somebody resumes it"}
    opening = schedule.next_opening(rules.window)
    if opening is not None:
        return {'code': 'outside_hours', 'text': _opening_text(rules, opening)}
    return {'code': 'open', 'text': rule}


def _hours_unreadable(values: Dict[str, Any]) -> bool:
    return values['hours_enabled'] and None in (values['hours_from'], values['hours_to'])


def _hours_note(rules: RenderRules, values: Dict[str, Any]) -> str:
    if _hours_unreadable(values):
        return BAD_TIMES_TEXT
    zone = schedule.unusable_timezone(rules.window)
    return BAD_ZONE_TEXT.format(zone) if zone else ''


def view(rules: RenderRules) -> Dict[str, Any]:
    """The settings with where they come from, and what they mean on this machine."""
    values = rules.values()
    desktop = not idle_detection.machine_is_headless()
    input_known = desktop and idle_detection.input_time_known()
    rule = _rule_text(rules, waits=rules.idle_enabled and input_known)
    return {
        'settings': {
            name: {'value': values[name], 'source': rules.sources[name],
                   'can_change': rules.sources[name] != ENVIRONMENT}
            for name in KEYS
        },
        'timezone': schedule.timezone_name(rules.window),
        'desktop': desktop,
        'input_time_known': input_known,
        'idle_note': NO_DESKTOP_TEXT if not desktop else '' if input_known else NO_INPUT_TIME_TEXT,
        'hours_note': _hours_note(rules, values),
        'rule': rule,
        'state': _state(rules, rule),
    }
