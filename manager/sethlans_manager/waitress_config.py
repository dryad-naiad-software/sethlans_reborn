# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Waitress tuning + port configuration helpers (Phase 5).

Centralises the env-var > settings file > spec-default hierarchy for
the five Waitress tunables and the two Waitress loopback ports so
``run_manager.py`` stays under the 300-line ceiling. The settings file
is ``sethlans.ini`` (:func:`shared.settings_file.settings_path`); callers
pass its path in.

Tunable defaults come from the Phase 5 "Waitress tuning" table of the
Waitress migration. Changing any default is a spec-level change.
"""

from __future__ import annotations

import configparser
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from sethlans_manager.body_limits import UPLOAD_BODY_LIMIT
from shared.loopback_port import DEFAULT_INTERNAL_PORT, internal_port
from shared.settings_file import read_settings

logger = logging.getLogger(__name__)

# --- Spec-fixed defaults (Phase 5) ---------------------------------------
DEFAULT_THREADS = 16
DEFAULT_CHANNEL_TIMEOUT = 300
DEFAULT_CONNECTION_LIMIT = 1000
# Ceiling for upload paths only; every other path gets the small limit
# (``waitress_body_limits``, issue #260).
DEFAULT_MAX_REQUEST_BODY_SIZE = UPLOAD_BODY_LIMIT  # 10 GiB + 2 MiB

# Public-origin Waitress listener (Caddy's public vhost proxies here).
DEFAULT_WAITRESS_PUBLIC_PORT = 8090
# Internal-origin Waitress listener (tray-helper loopback vhost).
DEFAULT_WAITRESS_INTERNAL_PORT = DEFAULT_INTERNAL_PORT


def _read_ini(ini_path: Path) -> configparser.RawConfigParser:
    """Return the settings file at *ini_path* parsed, empty on failure."""
    try:
        return read_settings(ini_path)
    except OSError as exc:
        print(
            f"[WARNING] Could not read the settings file: {exc}",
            file=sys.stderr,
        )
        return configparser.RawConfigParser(interpolation=None)


def _resolve_int(
    env_var: str,
    ini_key: str,
    default: int,
    ini_path: Path,
    *,
    ini_section: str = "server",
) -> int:
    """Resolve an integer tunable per the override hierarchy.

    Precedence: env var > settings file > spec default.
    Non-integer values fall through to the next tier with a warning.
    """
    raw = os.getenv(env_var)
    if raw is not None:
        try:
            return int(raw)
        except ValueError:
            logger.warning(
                "%s=%r is not an integer; falling back to ini/default.",
                env_var, raw,
            )

    cfg = _read_ini(ini_path)
    if cfg.has_option(ini_section, ini_key):
        raw = cfg.get(ini_section, ini_key)
        try:
            return int(raw)
        except ValueError:
            logger.warning(
                "Settings file [%s] %s=%r is not an integer; using default.",
                ini_section, ini_key, raw,
            )

    return default


def get_waitress_tuning(ini_path: Path) -> dict:
    """Return a dict of Waitress ``create_server`` tuning kwargs.

    Keys match the Waitress public API: ``threads``, ``channel_timeout``,
    ``connection_limit``, ``max_request_body_size``.
    """
    return {
        "threads": _resolve_int(
            "SETHLANS_MANAGER_WAITRESS_THREADS",
            "waitress_threads",
            DEFAULT_THREADS,
            ini_path,
        ),
        "channel_timeout": _resolve_int(
            "SETHLANS_MANAGER_WAITRESS_CHANNEL_TIMEOUT",
            "waitress_channel_timeout",
            DEFAULT_CHANNEL_TIMEOUT,
            ini_path,
        ),
        "connection_limit": _resolve_int(
            "SETHLANS_MANAGER_WAITRESS_CONNECTION_LIMIT",
            "waitress_connection_limit",
            DEFAULT_CONNECTION_LIMIT,
            ini_path,
        ),
        "max_request_body_size": _resolve_int(
            "SETHLANS_MANAGER_WAITRESS_MAX_REQUEST_BODY_SIZE",
            "waitress_max_request_body_size",
            DEFAULT_MAX_REQUEST_BODY_SIZE,
            ini_path,
        ),
    }


def get_waitress_public_port(ini_path: Path) -> int:
    """Resolve the public-origin Waitress listener port.

    Hierarchy: ``SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC`` >
    ``[server] waitress_loopback_port_public`` > ``8090``.
    """
    return _resolve_int(
        "SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC",
        "waitress_loopback_port_public",
        DEFAULT_WAITRESS_PUBLIC_PORT,
        ini_path,
    )


def get_waitress_internal_port(ini_path: Path) -> int:
    """Resolve the internal-origin Waitress listener port.

    The order and the handling of bad values are
    :func:`shared.loopback_port.internal_port`'s, the reader the tray and
    ``settings.py`` use too (issue #356).
    """
    return internal_port(ini_path)


# ---------------------------------------------------------------------
# Settings-module helpers (called from sethlans_manager.settings).
# ---------------------------------------------------------------------

def resolve_public_port_for_settings(config) -> Optional[int]:
    """Resolve the public-origin port from ``settings.py`` context.

    Returns ``None`` when neither the env var nor the settings file
    supplies an explicit value. This tolerance path preserves the
    Phase 2 middleware contract: ``UrlconfOriginMiddleware`` with
    ``WAITRESS_LOOPBACK_PORT_PUBLIC=None`` treats any non-internal
    ``SERVER_PORT`` as "public" and lets the request through. It keeps
    the Django test client (which defaults to ``SERVER_PORT=80``)
    working without a per-test override.

    ``run_manager.py`` does NOT consult this resolver — it calls
    :func:`get_waitress_public_port` which falls through to the spec
    default of 8090. Production serving therefore always binds to a
    concrete port even when this resolver returns ``None``.
    """
    raw = os.getenv("SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC")
    if raw is not None:
        return int(raw)
    if config.has_option("server", "waitress_loopback_port_public"):
        return int(config.get(
            "server", "waitress_loopback_port_public",
        ))
    return None
