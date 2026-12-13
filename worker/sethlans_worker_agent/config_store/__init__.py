# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Public API for the worker-side JSON config store (FR-24..FR-28).

Exports:
  * ``get_data_dir``           — the worker's data folder (tools/assets/
                                 output paths per FR-24a).
  * ``get_identity_dir``       — the worker's identity folder (config.json,
                                 tls/, setup state); never moves with the
                                 data folder.
  * ``SYSTEM_CONFIG_PATH``     — Linux system-wide path constant.
  * ``load``                   — merged dict from system + per-user.
  * ``save``                   — full-dict atomic write (rarely used).
  * ``load_strict``            — as ``load``, but raises ``ConfigReadError``
                                 when the per-user file exists and cannot
                                 be read or parsed (instead of ``{}``).
  * ``get(dotted_key, default)`` — lock-free nested read.
  * ``set(dotted_key, value)``   — thread-safe AND cross-process-safe
                                   load -> mutate -> save cycle.
  * ``set_many(pairs, expect=None)`` — several keys in one write;
                                   ``expect`` makes it a compare-and-set.
  * ``ConfigLockTimeoutError`` — raised when the file lock cannot be
                                 acquired within the timeout.
  * ``ConfigChangedError``     — an ``expect`` check failed; nothing written.

``set()`` MUST NEVER log argument values — NF-5 / FR-13. Only the
dotted key is logged.
"""

import logging
import threading
from typing import Any, Callable, Mapping, Optional, Tuple

from .io import (
    ConfigLockTimeoutError,
    CrossProcessLock,
    atomic_write,
    deep_merge,
    load_system_config,
    parse_json_file,
    read_json_file,
)
from .paths import (
    SYSTEM_CONFIG_PATH,
    get_data_dir,
    get_identity_dir,
    lockfile_path,
    user_config_path,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ConfigChangedError",
    "ConfigLockTimeoutError",
    "ConfigReadError",
    "SYSTEM_CONFIG_PATH",
    "get",
    "get_data_dir",
    "get_identity_dir",
    "load",
    "load_strict",
    "save",
    "set",
    "set_many",
]

# In-process lock that covers the full load -> mutate -> save cycle.
_config_lock = threading.Lock()


class ConfigReadError(OSError):
    """The per-user config file exists but could not be read or parsed."""


class ConfigChangedError(Exception):
    """A ``set_many`` ``expect`` check failed: another writer changed ``key`` since the caller read it.

    ``value`` is the stored value found (``None`` when missing). Nothing was written.
    """

    def __init__(self, key: str, value: Any):
        super().__init__(f"{key} was changed by another writer")
        self.key = key
        self.value = value


def load() -> dict:
    """Return the merged config dict (per-user overlays system-wide)."""
    system_cfg = load_system_config()
    user_cfg = read_json_file(user_config_path())
    return deep_merge(system_cfg, user_cfg)


def _read_user_strict() -> dict:
    """The per-user file's object ({} when missing); ``ConfigReadError`` when it exists but cannot be used."""
    path = user_config_path()
    try:
        user_cfg = parse_json_file(path)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as error:  # ValueError: JSONDecodeError, UnicodeDecodeError
        raise ConfigReadError(f"could not read {path.name}: {error}") from error
    if not isinstance(user_cfg, dict):
        raise ConfigReadError(f"{path.name} does not hold a JSON object")
    return user_cfg


def load_strict() -> dict:
    """As ``load``, but a per-user file that cannot be read or parsed raises ``ConfigReadError``.

    A missing file is not an error (a new worker has none). A lock-free
    reader can meet a file that is being replaced; callers that must not act
    on defaults then skip their pass or refuse their write.
    """
    user_cfg = _read_user_strict()
    return deep_merge(load_system_config(), user_cfg)


def save(config_dict: dict) -> None:
    """Persist the given dict to the per-user config path atomically."""
    atomic_write(user_config_path(), config_dict)


def _split_dotted(dotted_key: str) -> Tuple[str, ...]:
    if not dotted_key or not isinstance(dotted_key, str):
        raise ValueError("dotted_key must be a non-empty string")
    return tuple(dotted_key.split("."))


def _get_nested(data: dict, parts: Tuple[str, ...], default: Any) -> Any:
    current: Any = data
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def _set_nested(data: dict, parts: Tuple[str, ...], value: Any) -> None:
    current: dict = data
    for part in parts[:-1]:
        nxt = current.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            current[part] = nxt
        current = nxt
    current[parts[-1]] = value


def get(dotted_key: str, default: Any = None) -> Any:
    """Read a dotted key from the merged config (no lock on reads)."""
    parts = _split_dotted(dotted_key)
    return _get_nested(load(), parts, default)


def set(dotted_key: str, value: Any) -> None:  # noqa: A001 - module API
    """Write a dotted key under the full load -> mutate -> save lock.

    Thread-safe via a process-local mutex and cross-process-safe via a
    file lock on a sidecar ``config.json.lock``. NEVER logs ``value``
    (NF-5) — only the key.
    """
    set_many([(dotted_key, value)])


def set_many(pairs, expect: Optional[Mapping[str, Callable[[Any], bool]]] = None) -> None:
    """Write multiple dotted keys in a single lock-acquire-write cycle.

    Prevents half-configured state on crash — all mutations land in
    one atomic file write. ``pairs`` is an iterable of
    ``(dotted_key, value)`` tuples. Values are NEVER logged (NF-5).

    ``expect`` (compare-and-set) maps dotted keys to checks: inside both
    locks, after the file is read again, each check gets the stored value
    as ``load`` merges it (``None`` when missing); one returning false raises
    ``ConfigChangedError`` and nothing is written. The file is read strictly: one
    that exists but cannot be read or parsed raises ``ConfigReadError`` and is
    never overwritten.
    """
    pairs = list(pairs)
    resolved = [(_split_dotted(k), v) for k, v in pairs]
    checks = [(dotted, _split_dotted(dotted), check) for dotted, check in (expect or {}).items()]
    keys_only = [k for k, _ in pairs]
    logger.debug("config_store.set_many keys=%s", keys_only)
    with _config_lock:
        with CrossProcessLock(lockfile_path()):
            current = _read_user_strict()
            merged = deep_merge(load_system_config(), current) if checks else current
            for dotted, parts, check in checks:
                stored = _get_nested(merged, parts, None)
                if not check(stored):
                    raise ConfigChangedError(dotted, stored)
            for parts, value in resolved:
                _set_nested(current, parts, value)
            atomic_write(user_config_path(), current)
