# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What :class:`CaddySupervisor` checks before it spawns Caddy, and its errors."""

from __future__ import annotations

import os
import platform
from pathlib import Path
from typing import Dict, Mapping


class CaddyBinaryNotFoundError(RuntimeError):
    """Raised when the Caddy binary is missing or not executable."""


class CaddyfileNotFoundError(RuntimeError):
    """Raised when the external-Caddyfile env var points to a missing/unreadable path."""


def validate_binary(binary: Path) -> None:
    """Assert the Caddy binary exists and is executable."""
    if not binary.is_file():
        raise CaddyBinaryNotFoundError(f"Caddy binary not found at {binary}")
    if platform.system() != "Windows" and not os.access(binary, os.X_OK):
        raise CaddyBinaryNotFoundError(f"Caddy binary at {binary} is not executable")


def check_external_caddyfile(external: Path, env_name: str) -> None:
    """Assert the operator-supplied Caddyfile (Docker case) named by ``env_name`` can be read."""
    if not external.is_file():
        raise CaddyfileNotFoundError(f"{env_name} points to a non-existent file: {external}")
    if not os.access(external, os.R_OK):
        raise CaddyfileNotFoundError(f"{env_name} target is not readable: {external}")


def own_folders(caddyfile: Path) -> Dict[str, str]:
    """Caddy's folder for its own small files, beside ``caddyfile`` (#941).

    Without it Caddy writes ``instance.uuid`` and ``last_clean.json`` at every
    start into the account's own Caddy folder (``%APPDATA%\\Caddy``,
    ``~/.local/share/caddy``, ``~/Library/Application Support/Caddy``), which
    may be that of somebody's own Caddy. Caddy reads these two variables on
    every system and makes a folder ``caddy`` in them.
    """
    folder = str(Path(caddyfile).absolute().parent)
    return {"XDG_CONFIG_HOME": folder, "XDG_DATA_HOME": folder}


def env_overlay(mapping: Mapping[str, str], template_kwargs: Mapping[str, object],
                extra_env: Mapping[str, str]) -> Dict[str, str]:
    """The environment an external Caddyfile reads its values from."""
    overlay = {env_name: str(template_kwargs[name])
               for name, env_name in mapping.items() if name in template_kwargs}
    overlay.update(extra_env)
    return overlay
