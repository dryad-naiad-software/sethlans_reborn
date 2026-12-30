# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The FFmpeg that came with Sethlans (issues #835, #852).

The installer puts the pinned FFmpeg program into the manager's bundle,
in the folder ``INSTALLED_FFMPEG_FOLDER`` below ``sys._MEIPASS``. The
packaging code uses the same constant; this module imports without Django.
The Docker image runs from source and names its folder in the environment
variable ``INSTALLED_FFMPEG_DIR_ENV``.

The build checks the program against its pin. It is not checked again
here: signing changes the file, so its checksum no longer matches the
pin, and it lies in the program folder (in the image: a folder only root
can write) beside the manager itself.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional

from shared.frozen_paths import env_path, is_frozen

from .. import registry
from .constants import FFMPEG_VERSION, ffmpeg_binary_name
from .verify import VERIFY_TIMED_OUT_ERROR, VerifyTimedOutError, verify_runs

logger = logging.getLogger(__name__)

INSTALLED_FFMPEG_FOLDER = "ffmpeg"
INSTALLED_FFMPEG_DIR_ENV = "SETHLANS_MANAGER_INSTALLED_FFMPEG_DIR"


def _installed_folder() -> Optional[Path]:
    """The folder of the FFmpeg that came along; ``None`` when none did."""
    if is_frozen():
        return Path(sys._MEIPASS) / INSTALLED_FFMPEG_FOLDER
    return env_path(INSTALLED_FFMPEG_DIR_ENV)


def check_installed() -> Optional[registry.Status]:
    """Status of the installed FFmpeg, or ``None`` to look elsewhere.

    ``None`` when none came along (from source), and when the program is missing or
    does not run. One that only timed out (issue #411) is ``failed``: it is
    not shown to be broken, and a download would only time out again.
    """
    folder = _installed_folder()
    if folder is None:
        return None
    binary = folder / ffmpeg_binary_name()
    try:
        runs = verify_runs(binary)
    except VerifyTimedOutError:
        logger.error("The installed FFmpeg at %s timed out. Restart Sethlans to try again.", binary)
        return registry.Status(status="failed", error=VERIFY_TIMED_OUT_ERROR)
    if not runs:
        logger.error(
            "The installed FFmpeg at %s is missing or does not run; looking for "
            "another one. Installing Sethlans again (Docker: a new container) "
            "restores it.", binary,
        )
        return None
    return registry.Status(
        status="ready", source="installed", version=FFMPEG_VERSION, path=str(binary),
    )
