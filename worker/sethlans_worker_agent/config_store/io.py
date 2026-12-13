# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
I/O primitives for the worker config store:

  * Atomic write via tempfile + ``os.replace``. On Windows the replace
    and the reads are retried briefly while another handle holds the file
    (``shared.settings_file_io.replace_with_retry`` and ``read_limited``,
    the same retry as the shared settings file).
  * Restrictive file and directory permissions (``chmod 0o600`` /
    ``icacls /inheritance:r``) — best-effort with errors logged
    (FR-26).
  * Cross-process advisory file lock on a sidecar file: ``shared.config_lock``
    (the manager takes the same lock), here with the folder permissions.
  * JSON read/merge helpers (whole-file reads are lock-free per
    FR-27).
"""

import json
import logging
import os
import platform
import stat
import tempfile
from pathlib import Path
from typing import Optional

from shared.restrict_folder import ensure_restricted_dir
from shared.config_lock import ConfigLockTimeoutError, CrossProcessLock  # noqa: F401 - re-exported
from shared.settings_file_io import read_limited, replace_with_retry

from .paths import SYSTEM_CONFIG_PATH

logger = logging.getLogger(__name__)

MAX_CONFIG_BYTES = 16 * 1024 * 1024


def ensure_parent_dir(path: Path) -> None:
    """Create the parent directory and apply restrictive permissions (``shared.restrict_folder``)."""
    ensure_restricted_dir(path.parent)


def restrict_file_permissions(path: Path) -> None:
    if platform.system() == "Windows":
        return  # Parent directory ACL already restricts the file.
    try:
        os.chmod(path, 0o600)
    except OSError as e:
        logger.error("Failed to chmod config file %s: %s", path, e)


def atomic_write(path: Path, data: dict) -> None:
    ensure_parent_dir(path)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".config_", suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        replace_with_retry(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    restrict_file_permissions(path)


def parse_json_file(path: Path):
    """The JSON value in ``path``; Windows sharing errors retried (``read_limited``).

    Raises ``FileNotFoundError``, ``OSError`` (also for a file over
    ``MAX_CONFIG_BYTES``) and ``ValueError`` (not UTF-8 or not JSON).
    """
    raw = read_limited(path, MAX_CONFIG_BYTES)
    if len(raw) > MAX_CONFIG_BYTES:
        raise OSError(f"{path.name} is larger than {MAX_CONFIG_BYTES} bytes")
    return json.loads(raw.decode("utf-8"))


def read_json_file(path: Path) -> dict:
    try:
        data = parse_json_file(path)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:  # ValueError: JSONDecodeError, UnicodeDecodeError
        logger.warning("Failed to read config file %s: %s", path, e)
        return {}
    if not isinstance(data, dict):
        logger.warning(
            "Config file %s did not contain a JSON object", path,
        )
        return {}
    return data


def load_system_config() -> dict:
    path: Optional[Path] = SYSTEM_CONFIG_PATH
    if path is None or not path.exists():
        return {}
    try:
        st = path.stat()
    except OSError as e:
        logger.warning("Could not stat system config %s: %s", path, e)
        return {}
    if stat.S_IMODE(st.st_mode) & 0o004:
        logger.warning(
            "system-wide config %s is world-readable; refusing to load",
            path,
        )
        return {}
    return read_json_file(path)


def deep_merge(base: dict, overlay: dict) -> dict:
    """Return ``base`` with ``overlay`` recursively merged on top."""
    out = dict(base)
    for key, value in overlay.items():
        if (
            key in out
            and isinstance(out[key], dict)
            and isinstance(value, dict)
        ):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out
