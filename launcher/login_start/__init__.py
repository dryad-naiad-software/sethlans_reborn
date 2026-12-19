# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Start at login (FR-AL-3, FR-AL-4, FR-AL-5): make the per-user login entry match a setting.

``apply(enabled)`` writes (or removes) the Windows ``Run`` value, the macOS LaunchAgent or the Linux
autostart file, each starting the installed program with ``--no-browser``. It only acts in a frozen
build, outside a custom settings folder, and not under ``SETHLANS_LOGIN_START=skip``. Every
input is injectable; an error becomes a :class:`Result` with status ``failed``, never an exception.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Mapping, Optional

from launcher.login_start import linux, macos, windows
from launcher.login_start import result as res
from launcher.login_start.result import Result

logger = logging.getLogger(__name__)

SKIP_ENV = "SETHLANS_LOGIN_START"

__all__ = ["apply", "skip_reason", "Result"]


def skip_reason(env: Mapping[str, str], frozen: bool) -> Optional[str]:
    """Why the entry is not touched here (FR-AL-3), or ``None``."""
    if not frozen:
        return "not a frozen build"
    if env.get("SETHLANS_SETTINGS_DIR") or env.get("SETHLANS_SETTINGS_FILE"):
        return "a custom settings location is set"
    if env.get(SKIP_ENV, "").strip().lower() == "skip":
        return f"{SKIP_ENV}=skip"
    return None


def apply(enabled: bool, *, program: Optional[Path] = None, env: Optional[Mapping[str, str]] = None,
          platform: Optional[str] = None, home: Optional[Path] = None, registry=None,
          frozen: Optional[bool] = None, statvfs=None) -> Result:
    """Make the login entry match ``enabled``; see the module docstring."""
    env = os.environ if env is None else env
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    reason = skip_reason(env, frozen)
    if reason:
        logger.info("Start at login not applied: %s.", reason)
        return Result(res.SKIPPED)
    platform = sys.platform if platform is None else platform
    try:
        program = Path(sys.executable).resolve() if program is None else program
        if platform.startswith("win"):
            return windows.apply(enabled, program, registry or windows.WinregRegistry())
        home = Path.home() if home is None else home
        if platform == "darwin":
            return macos.apply(enabled, program, home, statvfs)
        if platform.startswith("linux"):
            return linux.apply(enabled, program, home, env)
    except (OSError, ValueError) as error:
        logger.warning("Start at login could not be applied: %s", error)
        return res.failed(error)
    logger.info("Start at login not applied: unsupported platform %s.", platform)
    return Result(res.SKIPPED)
