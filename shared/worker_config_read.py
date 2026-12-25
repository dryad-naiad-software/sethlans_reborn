# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's config files, read by programs that import no worker code (issue #697).

The launcher and the tray need the port of the worker page, which may be set
in the worker's files. :func:`stored_value` is the one lookup in them, used by
the worker too (``sethlans_worker_agent.config.get_config_value``, after the
environment): ``config.json``, then the legacy ``config.ini``, then the default.

:func:`read_worker_files` reads what the worker's own ``config_store.load`` and
``config`` read: the system-wide ``worker.json`` (Linux, refused when others may
read it) under ``config.json`` of the identity folder, and ``config.ini``. As
there, a JSON file that is missing, unreadable or half-written counts as empty;
nothing is written or locked. The worker logs what it ignored, so this module
does only at debug level: the launcher asks many times while the worker starts.
"""
from __future__ import annotations

import configparser
import json
import logging
import platform
import stat
from pathlib import Path
from typing import Any, Optional

from shared import frozen_paths
from shared.settings_file_io import read_limited

logger = logging.getLogger(__name__)

MAX_CONFIG_BYTES = 16 * 1024 * 1024
SYSTEM_CONFIG_PATH: Optional[Path] = (
    Path("/etc/sethlans/worker.json") if platform.system() == "Linux" else None)


def stored_value(json_config: dict, ini: configparser.ConfigParser, section: str, key: str, default: Any,
                 is_int: bool = False) -> Any:
    """``[section] key`` from the worker's files, else ``default``.

    A JSON value that is no number falls through to ``config.ini``; one there raises ``ValueError``.
    """
    json_section = json_config.get(section)
    if isinstance(json_section, dict) and key in json_section:
        value = json_section[key]
        if not is_int:
            return value
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):  # OverflowError: JSON's Infinity
            pass
    if ini.has_option(section, key):
        return ini.getint(section, key) if is_int else ini.get(section, key)
    return int(default) if is_int else default


def legacy_ini_path() -> Path:
    """The worker's ``config.ini``: beside its package, which an installed worker has in ``_internal``."""
    return frozen_paths.get_worker_dir() / ("_internal" if frozen_paths.is_frozen() else "") / "config.ini"


def _read_object(path: Path) -> dict:
    try:
        raw = read_limited(path, MAX_CONFIG_BYTES)
        data = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_CONFIG_BYTES else None
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:
        logger.debug("Could not read %s: %s", path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def _read_system_object() -> dict:
    try:
        if SYSTEM_CONFIG_PATH is None or stat.S_IMODE(SYSTEM_CONFIG_PATH.stat().st_mode) & 0o004:
            return {}
    except OSError:
        return {}
    return _read_object(SYSTEM_CONFIG_PATH)


def read_worker_files() -> tuple[dict, configparser.ConfigParser]:
    """``(json_config, ini)`` for :func:`stored_value`, sections merged one level deep.

    Raises ``ValueError`` for a ``config.ini`` that cannot be parsed: the worker does not start with one.
    """
    merged = _read_system_object()
    for section, values in _read_object(frozen_paths.get_identity_dir("worker") / "config.json").items():
        below = merged.get(section)
        merged[section] = {**below, **values} if isinstance(below, dict) and isinstance(values, dict) else values
    ini = configparser.ConfigParser()
    try:
        ini.read(legacy_ini_path())
    except (configparser.Error, UnicodeDecodeError):
        # Without its cause: that quotes lines of the file, which may hold the worker's token, and the launcher logs it.
        raise ValueError("the worker's config.ini is not a valid settings file") from None
    return merged, ini
