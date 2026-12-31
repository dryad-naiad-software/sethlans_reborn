# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
When this machine may render: idle detection and working hours, as one set (issue #886).

``current()`` is the only way to these settings. It reads ``config.json``
afresh and returns one frozen ``RenderRules``: environment variables first,
then ``config.json``, the legacy ``config.ini`` and the defaults. The file is
replaced as a whole, so a set never mixes old and new values; whoever needs
several values for one decision takes them from one ``current()``. A saved or
hand-made change is in effect at the reader's next look. While the file cannot
be read, the last set read stays in effect.

``save()`` is the worker page's way to change them. It writes only the values
that differ, through ``config_store.set_many`` (its lock, its atomic write), so
a save beside another one, or beside the graphics card settings, loses nothing.
"""
import copy
import dataclasses
import logging
import os
import threading
from functools import partial
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple

from sethlans_worker_agent import config, config_idle, config_store

logger = logging.getLogger(__name__)

ENVIRONMENT, CONFIG_FILE, DEFAULT = 'environment', 'config_file', 'default'
SAME_TIME_TEXT = "The hours must not begin and end at the same time."
NO_TIMES_TEXT = "Say from when until when this machine may render."

# Each value the page can change: its key in config.json. The hours have no environment variables.
_WINDOW = 'scheduling.claim_window.'
KEYS = MappingProxyType({
    'idle_detection': 'idle_detection.enabled',
    'idle_minutes': 'idle_detection.idle_threshold_seconds',
    'hours_enabled': _WINDOW + 'enabled',
    'hours_days': _WINDOW + 'days',
    'hours_from': _WINDOW + 'start',
    'hours_to': _WINDOW + 'end',
    'hours_override_idle': _WINDOW + 'overrides_idle_detection',
})
_IDLE_ENV = tuple(
    f'SETHLANS_IDLE_DETECTION_{key}' for key in (
        'ENABLED', 'IDLE_THRESHOLD_SECONDS', 'GPU_UTILIZATION_THRESHOLD', 'CPU_UTILIZATION_THRESHOLD',
        'SLOW_PATH_THRESHOLD_SECONDS', 'GRACE_PERIOD_CAP_SECONDS', 'CREATIVE_APP_NAMES'))


class FixedByEnvironment(Exception):
    """A save would change values an environment variable sets; ``names`` are those of ``KEYS``."""

    def __init__(self, names: Tuple[str, ...]):
        super().__init__(', '.join(names))
        self.names = names


@dataclasses.dataclass(frozen=True)
class RenderRules:
    """The settings in effect at one moment. ``window`` is shared by all readers: never change it."""
    idle_enabled: bool = True
    idle_seconds: int = 900
    gpu_limit: int = 20
    cpu_limit: int = 70
    slow_path_seconds: int = 90
    grace_cap_seconds: int = 120
    art_programs: Tuple[str, ...] = ()
    window: Dict[str, Any] = dataclasses.field(default_factory=dict)
    sources: Mapping[str, str] = dataclasses.field(default_factory=dict)  # for the names of KEYS

    def window_copy(self) -> Dict[str, Any]:
        return copy.deepcopy(self.window)

    def values(self) -> Dict[str, Any]:
        """The values of ``KEYS`` as the page shows them; a time that is not set or not readable is None."""
        from sethlans_worker_agent.idle_detection import schedule  # that package reads these rules
        minutes = self.idle_seconds / 60
        return {
            'idle_detection': self.idle_enabled,
            'idle_minutes': int(minutes) if minutes.is_integer() else round(minutes, 2),
            'hours_enabled': bool(self.window.get('enabled', False)),
            'hours_days': schedule.day_names(self.window),
            'hours_from': schedule.time_text(self.window, 'start'),
            'hours_to': schedule.time_text(self.window, 'end'),
            'hours_override_idle': bool(self.window.get('overrides_idle_detection', False)),
        }


_lock = threading.Lock()  # the three below
_seen: Any = None  # the parts of the file and the environment ``_rules`` was built from
_rules: Optional[RenderRules] = None
_unreadable = False
_save_lock = threading.Lock()


def _parts(stored: dict):
    return stored.get('idle_detection'), stored.get('scheduling'), [os.environ.get(name) for name in _IDLE_ENV]


def _source(stored: dict, name: str) -> str:
    *sections, key = KEYS[name].split('.')
    if sections == ['idle_detection']:
        if config._env_var_name(sections[0], key) in os.environ:
            return ENVIRONMENT
        if config.config_parser.has_option(sections[0], key):
            return CONFIG_FILE
        holder = stored.get(sections[0])
    else:
        holder = config_idle.load_schedule_config(stored)
    return CONFIG_FILE if isinstance(holder, dict) and key in holder else DEFAULT


def _build(stored: dict) -> RenderRules:
    idle = config_idle.load_idle_config(partial(config.get_config_value, stored=stored), config._validate_int)
    return RenderRules(
        idle_enabled=idle['IDLE_DETECTION_ENABLED'],
        idle_seconds=idle['IDLE_THRESHOLD_SECONDS'],
        gpu_limit=idle['IDLE_GPU_UTILIZATION_THRESHOLD'],
        cpu_limit=idle['IDLE_CPU_UTILIZATION_THRESHOLD'],
        slow_path_seconds=idle['IDLE_SLOW_PATH_THRESHOLD_SECONDS'],
        grace_cap_seconds=idle['IDLE_GRACE_PERIOD_CAP_SECONDS'],
        art_programs=tuple(idle['IDLE_CREATIVE_APP_NAMES']),
        window=config_idle.load_schedule_config(stored),
        sources=MappingProxyType({name: _source(stored, name) for name in KEYS}),
    )


def _take(stored: dict) -> RenderRules:
    """The rules of a config just read; the same object while nothing changed. Under ``_lock``."""
    global _seen, _rules, _unreadable
    _unreadable = False
    parts = _parts(stored)
    if _rules is None or parts != _seen:
        _rules, _seen = _build(stored), parts
    return _rules


def current() -> RenderRules:
    """The settings in effect now, as one set."""
    global _unreadable
    with _lock:
        try:
            return _take(config_store.load_strict())
        except config_store.ConfigReadError as error:
            if not _unreadable:
                logger.warning("The settings for when to render could not be read (%s); %s until they can.", error,
                               "the defaults count" if _rules is None else "the last ones stay in effect")
            _unreadable = True
            return _rules if _rules is not None else _build({})


def save(wanted: Mapping[str, Any]) -> RenderRules:
    """Save valid values for some names of ``KEYS``, all or none; the rules then in effect.

    A value that is in effect already is no change and is not written. Raises
    ``FixedByEnvironment``, ``ValueError`` (one plain sentence) when the hours
    make no sense together, and the config store's errors.
    """
    with _save_lock:
        with _lock:
            rules = _take(config_store.load_strict())
        before = rules.values()
        changes = {name: value for name, value in wanted.items() if value != before[name]}
        fixed = tuple(name for name in changes if rules.sources[name] == ENVIRONMENT)
        if fixed:
            raise FixedByEnvironment(fixed)
        if not changes:
            return rules
        _check_hours({**before, **changes}, changes)
        config_store.set_many([
            (KEYS[name], value * 60 if name == 'idle_minutes' else value) for name, value in changes.items()])
        logger.info("Saved when this machine renders: %s.", ', '.join(f'{name}={changes[name]}' for name in changes))
        return current()


def _check_hours(after: Mapping[str, Any], changes: Mapping[str, Any]) -> None:
    if not after['hours_enabled'] or not any(name.startswith('hours_') for name in changes):
        return
    if after['hours_from'] is None or after['hours_to'] is None:
        raise ValueError(NO_TIMES_TEXT)
    if after['hours_from'] == after['hours_to']:
        raise ValueError(SAME_TIME_TEXT)
