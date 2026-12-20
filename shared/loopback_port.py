# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager's internal loopback port, and the worker page's port (issue #356).

One reader each, for the manager (Waitress's internal listener,
``sethlans_manager.waitress_config.get_waitress_internal_port``), the
launcher's health checks, ``settings.py`` and the tray, so they cannot disagree.

:func:`internal_port`: ``SETHLANS_MANAGER_LOOPBACK_PORT`` (legacy), then
``SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL``, then ``[server]
waitress_loopback_port_internal``, then ``[server] loopback_port``
(legacy), else 8088. A value that is not a port number (1..65535) is
skipped with a warning, as is an unreadable settings file.

:func:`worker_page_port`: ``SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT``, then
``SETHLANS_WORKER_UI_PORT``, else 8081; a value that is not a port number
is a ``ValueError``, never a silent default.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

from shared import settings_file

logger = logging.getLogger(__name__)

DEFAULT_INTERNAL_PORT = 8088
INTERNAL_PORT_ENVS = ("SETHLANS_MANAGER_LOOPBACK_PORT", "SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL")
INTERNAL_PORT_KEYS = ("waitress_loopback_port_internal", "loopback_port")
DEFAULT_WORKER_PAGE_PORT = 8081
# The worker's own names for its public port (worker config: env first).
WORKER_PORT_ENVS = ("SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT", "SETHLANS_WORKER_UI_PORT")


def _valid(raw: str) -> bool:
    return raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 65535


def _from_env(name: str) -> Optional[int]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    if not _valid(raw):
        logger.warning("%s=%r is not a port number; trying the next source", name, raw)
        return None
    return int(raw)


def internal_port(ini_path=None) -> int:
    """The manager's internal loopback port (module doc)."""
    for name in INTERNAL_PORT_ENVS:
        port = _from_env(name)
        if port is not None:
            return port
    try:
        cfg = settings_file.read_settings(ini_path)
    except OSError as exc:  # SettingsFileError is an OSError
        logger.warning("Could not read the loopback port from the settings file: %s", exc)
        return DEFAULT_INTERNAL_PORT
    for key in INTERNAL_PORT_KEYS:
        raw = cfg.get("server", key, fallback="").strip()
        if not raw:
            continue
        if _valid(raw):
            return int(raw)
        logger.warning("Settings file [server] %s = %r is not a port number; trying the next source", key, raw)
    return DEFAULT_INTERNAL_PORT


def worker_page_port() -> int:
    """The worker page's port (module doc)."""
    for name in WORKER_PORT_ENVS:
        raw = os.environ.get(name, "").strip()
        if raw:
            if not _valid(raw):
                raise ValueError(f"{name}={raw!r} is not a port number")
            return int(raw)
    return DEFAULT_WORKER_PAGE_PORT
