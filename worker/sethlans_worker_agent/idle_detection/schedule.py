# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Scheduling time-window gate (FR-8).

Determines whether the current wall-clock time falls inside the
configured claim window, respecting day-of-week filtering, cross-
midnight windows, and IANA timezone specifications.
"""
import logging
from datetime import datetime, time as dt_time
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

# Lowercase 3-letter day abbreviations to Python weekday int (Monday=0).
_DAY_MAP = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3,
    "fri": 4, "sat": 5, "sun": 6,
}

_ALL_DAYS = list(_DAY_MAP.keys())

# What the log already names: the hours are looked at every few seconds, and at every look at the worker page.
_unusable_zones: Set[str] = set()
_unreadable_times: Set[str] = set()

DEFAULT_TIMES = {"start": "00:00", "end": "23:59"}

# What a time or time zone of any JSON type can raise.
_TIME_ERRORS = (ValueError, TypeError, AttributeError)


def _parse_time(time_str: str) -> dt_time:
    """Parse an HH:MM string to a datetime.time object."""
    parts = time_str.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time format: {time_str!r}")
    return dt_time(int(parts[0]), int(parts[1]))


def _named_zone(window_config: Dict[str, Any]) -> Tuple[str, Optional[ZoneInfo]]:
    """The time zone the config names, "" for the computer's own, and the zone when it can be used here."""
    name = str(window_config.get("timezone") or "")
    if name.lower() in ("", "local"):
        return "", None
    try:
        return name, ZoneInfo(name)
    except (ZoneInfoNotFoundError, KeyError, ValueError, OSError):  # the last two: a name that is a path or folder
        if name not in _unusable_zones:
            _unusable_zones.add(name)
            logger.warning("The time zone %r of the working hours cannot be used on this computer; "
                           "the hours count in the computer's own time.", name)
        return name, None


def _now(window_config: Dict[str, Any]) -> datetime:
    """The current time in the zone of the hours; without a usable one the computer's own, DST respected."""
    _name, zone = _named_zone(window_config)
    return datetime.now(tz=zone or datetime.now().astimezone().tzinfo)


def _parse_allowed_days(days_cfg):
    """Parse day-of-week config into a set of weekday ints."""
    if not days_cfg or not isinstance(days_cfg, (list, tuple, set)):
        return set(_DAY_MAP.values())
    allowed = set()
    for d in days_cfg:
        day_int = _DAY_MAP.get(str(d).lower().strip())
        if day_int is not None:
            allowed.add(day_int)
    return allowed if allowed else set(_DAY_MAP.values())


def _check_time_in_window(current_time, start, end, weekday, allowed_days):
    """Check if current_time is inside the start-end window; equal times mean the whole of each allowed day."""
    if start == end:
        return weekday in allowed_days
    if start <= end:
        # Same-day window: e.g. 09:00 - 17:00
        return weekday in allowed_days and start <= current_time <= end
    # Cross-midnight window: e.g. 18:00 - 07:00
    if current_time >= start:
        return weekday in allowed_days
    if current_time <= end:
        yesterday = (weekday - 1) % 7
        return yesterday in allowed_days
    return False


def overrides_idle_detection(window_config: Dict[str, Any]) -> bool:
    """True inside a claim window that says the worker renders whether or not somebody is there."""
    return (
        isinstance(window_config, dict)
        and bool(window_config.get("overrides_idle_detection", False))
        and is_inside_claim_window(window_config)
    )


def _closed_now(window_config: Dict[str, Any]):
    """``(now, start, allowed days)`` when a window is in force and the current time is outside it, else None.

    ``start`` is midnight where the hours are the whole day.
    """
    if not isinstance(window_config, dict) or not window_config.get("enabled", False):
        return None
    try:
        start = _parse_time(window_config.get("start", DEFAULT_TIMES["start"]))
        end = _parse_time(window_config.get("end", DEFAULT_TIMES["end"]))
    except _TIME_ERRORS as exc:
        times = repr((window_config.get("start"), window_config.get("end")))
        if times not in _unreadable_times:
            _unreadable_times.add(times)
            logger.warning("Invalid claim_window time config %s: %s", times, exc)
        return None
    now = _now(window_config)
    allowed_days = _parse_allowed_days(window_config.get("days"))
    if _check_time_in_window(now.time(), start, end, now.weekday(), allowed_days):
        return None
    return now, dt_time(0, 0) if start == end else start, allowed_days


def is_inside_claim_window(window_config: Dict[str, Any]) -> bool:
    """Check if the current time falls inside the configured claim window.

    Handles cross-midnight windows, day-of-week filtering, timezone via
    zoneinfo.ZoneInfo, and DST transitions.

    Returns True if no window is configured (enabled=false).
    """
    return _closed_now(window_config) is None


def next_opening(window_config: Dict[str, Any]) -> Optional[Tuple[int, int, str]]:
    """Outside the hours: when they begin next, as ``(days from today, weekday, "HH:MM")``; else None."""
    closed = _closed_now(window_config)
    if closed is None:
        return None
    now, start, allowed_days = closed
    ahead = next(days for days in range(8)
                 if (now.weekday() + days) % 7 in allowed_days and (days or start > now.time()))
    return ahead, (now.weekday() + ahead) % 7, start.strftime("%H:%M")


def day_names(window_config: Dict[str, Any]) -> List[str]:
    """The days that count, Monday first, as ``mon`` to ``sun``."""
    allowed_days = _parse_allowed_days(window_config.get("days"))
    return [name for name in _ALL_DAYS if _DAY_MAP[name] in allowed_days]


def time_text(window_config: Dict[str, Any], key: str) -> Optional[str]:
    """``start`` or ``end`` as "HH:MM"; None when it cannot be read, or is not set while the hours are off."""
    if key not in window_config and not window_config.get("enabled", False):
        return None
    try:
        return _parse_time(window_config.get(key, DEFAULT_TIMES[key])).strftime("%H:%M")
    except _TIME_ERRORS:
        return None


def timezone_name(window_config: Dict[str, Any]) -> Optional[str]:
    """The named time zone the hours are in; None for the computer's own time."""
    name, zone = _named_zone(window_config)
    return name if zone is not None else None


def unusable_timezone(window_config: Dict[str, Any]) -> Optional[str]:
    """The configured time zone that cannot be used on this computer, else None."""
    name, zone = _named_zone(window_config)
    return name if name and zone is None else None
