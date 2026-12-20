# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager's public HTTPS port: one reader for every program (issue #371).

``SETHLANS_MANAGER_PORT``, then ``[server] port`` of the settings file,
then 8080. The launcher's Caddy, the manager's own address (start banner,
local worker enrollment, admin summary), the container entrypoint and the
setup form all read it here, so they cannot disagree. An empty variable counts as
unset; a value that is not a port number (1..65535) is a ``ValueError``
naming where it came from, never a silent default. An unreadable settings
file counts as no setting (a warning is logged).
"""

from __future__ import annotations

import logging
import os
from typing import Optional

from shared import settings_file

PORT_ENV = "SETHLANS_MANAGER_PORT"
DEFAULT_PUBLIC_PORT = 8080

logger = logging.getLogger(__name__)


def _parse(raw: str, where: str) -> int:
    raw = raw.strip()
    if not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 65535):
        raise ValueError(f"{where} = {raw!r} is not a port number")
    return int(raw)


def env_port() -> Optional[int]:
    """``SETHLANS_MANAGER_PORT`` when it holds a valid port, else ``None`` (never raises)."""
    try:
        raw = os.environ.get(PORT_ENV, "").strip()
        return _parse(raw, PORT_ENV) if raw else None
    except ValueError:
        return None


def configured_port(ini_path=None) -> Optional[int]:
    """The port the user set (variable, then ``[server] port``), else ``None``.

    Raises ``ValueError`` for a value that is not a port number.
    """
    raw = os.environ.get(PORT_ENV, "").strip()
    if raw:
        return _parse(raw, PORT_ENV)
    try:
        raw = settings_file.read_settings(ini_path).get(
            settings_file.SECTION_SERVER, settings_file.KEY_SERVER_PORT, fallback="",
        ).strip()
    except OSError as exc:  # SettingsFileError is an OSError
        logger.warning("Could not read the settings file: %s", exc)
        return None
    return _parse(raw, "[server] port") if raw else None


def manager_public_port(ini_path=None) -> int:
    """The manager's public port: :func:`configured_port`, else 8080."""
    port = configured_port(ini_path)
    return DEFAULT_PUBLIC_PORT if port is None else port
