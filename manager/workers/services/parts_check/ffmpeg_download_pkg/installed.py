# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The FFmpeg that came with the installer (issue #835).

The installer puts the pinned FFmpeg program into the manager's bundle,
in the folder ``INSTALLED_FFMPEG_FOLDER`` below ``sys._MEIPASS``. The
packaging code uses the same constant; this module imports without Django.

The build checks the program against its pin. It is not checked again
here: signing changes the file, so its checksum no longer matches the
pin, and it lies in the program folder beside the manager itself.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional

from shared.frozen_paths import is_frozen

from .. import registry
from .constants import FFMPEG_VERSION, ffmpeg_binary_name
from .verify import VERIFY_TIMED_OUT_ERROR, VerifyTimedOutError, verify_runs

logger = logging.getLogger(__name__)

INSTALLED_FFMPEG_FOLDER = "ffmpeg"


def check_installed() -> Optional[registry.Status]:
    """Status of the installed FFmpeg, or ``None`` to look elsewhere.

    ``None`` when running from source, and when the program is missing or
    does not run. One that only timed out (issue #411) is ``failed``: it is
    not shown to be broken, and a download would only time out again.
    """
    if not is_frozen():
        return None
    binary = Path(sys._MEIPASS) / INSTALLED_FFMPEG_FOLDER / ffmpeg_binary_name()
    try:
        runs = verify_runs(binary)
    except VerifyTimedOutError:
        logger.error("The installed FFmpeg at %s timed out. Restart Sethlans to try again.", binary)
        return registry.Status(status="failed", error=VERIFY_TIMED_OUT_ERROR)
    if not runs:
        logger.error(
            "The installed FFmpeg at %s is missing or does not run; looking for "
            "another one. Installing Sethlans again restores it.", binary,
        )
        return None
    return registry.Status(
        status="ready", source="installed", version=FFMPEG_VERSION, path=str(binary),
    )
