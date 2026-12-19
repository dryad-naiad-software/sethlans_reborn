# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The macOS login entry: a LaunchAgent plist (FR-AL-4). No ``launchctl`` call; launchd reads it at the next login."""
from __future__ import annotations

import os
import plistlib
from pathlib import Path
from typing import Callable, Optional

from launcher.login_start import _files
from launcher.login_start import result as res

LABEL = "com.dryadandnaiad.sethlans"
ST_RDONLY = getattr(os, "ST_RDONLY", 1)  # absent from os on Windows


def plist_path(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def plist_bytes(program: Path) -> bytes:
    """The agent: run at login in the graphical session, no ``KeepAlive``."""
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [str(program), "--no-browser"],
        "RunAtLoad": True,
        "LimitLoadToSessionType": "Aqua",
    }, fmt=plistlib.FMT_XML)


def _unusable(program: Path, statvfs: Callable) -> bool:
    """True for a run from a translocated (quarantined) copy or from a read-only volume (a DMG)."""
    if "/AppTranslocation/" in program.as_posix():
        return True
    if statvfs is None:
        return False
    try:
        return bool(statvfs(str(program)).f_flag & ST_RDONLY)
    except OSError:
        return False


def apply(enabled: bool, program: Path, home: Path, statvfs: Optional[Callable] = None) -> res.Result:
    """Make the plist match ``enabled``; refuse (leaving an existing plist alone) from a DMG or translocated copy."""
    statvfs = getattr(os, "statvfs", None) if statvfs is None else statvfs
    path = plist_path(home)
    if not enabled:
        return res.removed(str(path)) if _files.remove_file(path) else res.Result(res.UNCHANGED)
    if _unusable(program, statvfs):
        return res.Result(res.REFUSED, res.NOTE_MOVE_TO_APPLICATIONS)
    wanted = plist_bytes(program)
    if _files.read_bytes(path) == wanted:
        return res.Result(res.UNCHANGED)
    _files.write_atomic(path, wanted)
    return res.Result(res.APPLIED)
