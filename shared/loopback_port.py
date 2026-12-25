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

:func:`worker_page_port`: the port the worker's Caddy listens on, as the worker
itself works it out (issue #697, ``sethlans_worker_agent.config``):
``caddy_public_tls_port`` (1024..65535), else ``ui_port``, else 8081, each from
``SETHLANS_WORKER_<KEY>``, the worker's ``config.json``, its legacy
``config.ini``. In the environment a value that is not a port number is a
``ValueError``, never a silent default; so is one in ``config.ini`` that is not
a number, which stops the worker too. Any other number out of range is
skipped, as the worker does. The files are read at each call: a worker
started again after a change is asked on its new port.
"""

from __future__ import annotations

import configparser
import logging
import os
from typing import Optional

from shared import settings_file, worker_config_read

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
    files = worker_config_read.read_worker_files()
    public_env, ui_env = WORKER_PORT_ENVS
    ui_port = _worker_port(files, ui_env, DEFAULT_WORKER_PAGE_PORT, 1)
    return _worker_port(files, public_env, ui_port, 1024)


def _worker_port(files, env_name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(env_name, "").strip()
    key = env_name.removeprefix("SETHLANS_WORKER_").lower()
    if raw:
        if not _valid(raw):
            raise ValueError(f"{env_name}={raw!r} is not a port number")
        port = int(raw)
    else:
        try:
            port = worker_config_read.stored_value(*files, "worker", key, default, is_int=True)
        except (ValueError, configparser.Error) as exc:
            raise ValueError(f"{key} in the worker's config.ini is not a port number") from exc
    return port if minimum <= port <= 65535 else default
