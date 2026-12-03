# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender scene cache configuration, section ``[scenes]`` (Blender scenes
SC-WK-7).

Read like ``config_unreal``: env ``SETHLANS_SCENES_<KEY>``, then the JSON
config store, then the legacy ``config.ini``, then the default
(``config.get_config_value``). Every value is read once, at import; a
change needs a worker restart. A malformed or out-of-range value falls back
to its default with a WARNING; this module never raises at import.

| Key | Default | Range |
|---|---|---|
| ``CACHE_MAX_GB`` | 50 | 5 to 100,000 |
| ``MIN_FREE_GB`` | 20 | 1 to 10,000 |
| ``MAX_AGE_DAYS`` | 14 | 0 (off) to 3,650 |
| ``STALL_SECONDS`` | 120 | 10 to 3,600 |
"""
import logging
from typing import Any, Callable, Dict, Optional

from sethlans_worker_agent import config

logger = logging.getLogger(__name__)

SECTION = 'scenes'
GIB = 1024 ** 3
DAY_SECONDS = 24 * 3600

# (KEY, default, minimum, maximum)
_INT_SETTINGS = (
    ('CACHE_MAX_GB', 50, 5, 100000),
    ('MIN_FREE_GB', 20, 1, 10000),
    ('MAX_AGE_DAYS', 14, 0, 3650),
    ('STALL_SECONDS', 120, 10, 3600),
)

Getter = Callable[[str, str, Any], Any]


def _default_getter(section: str, key: str, default: Any) -> Any:
    return config.get_config_value(section, key, default)


def _as_int(get_value: Getter, key: str, default: int, low: int, high: int) -> int:
    name = f'{SECTION}.{key.lower()}'
    try:
        raw = get_value(SECTION, key.lower(), default)
    except Exception as exc:  # noqa: BLE001 - never raise at import
        logger.warning("Config '%s' could not be read (%s); using the default.", name, exc)
        return default
    value = None
    if isinstance(raw, int) and not isinstance(raw, bool):
        value = raw
    elif isinstance(raw, str):
        try:
            value = int(raw.strip())
        except ValueError:
            value = None
    if value is None:
        logger.warning("Config '%s' has non-integer value %r. Falling back to default: %s", name, raw, default)
        return default
    return config._validate_int(name, value, default, low, high)


def load(get_value: Optional[Getter] = None) -> Dict[str, int]:
    """Read and validate every ``[scenes]`` setting. Never raises."""
    get_value = get_value or _default_getter
    return {key: _as_int(get_value, key, default, low, high) for key, default, low, high in _INT_SETTINGS}


_values = load()

CACHE_MAX_GB: int = _values['CACHE_MAX_GB']
MIN_FREE_GB: int = _values['MIN_FREE_GB']
MAX_AGE_DAYS: int = _values['MAX_AGE_DAYS']
STALL_SECONDS: int = _values['STALL_SECONDS']
