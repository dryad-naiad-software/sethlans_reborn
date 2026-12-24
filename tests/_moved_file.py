# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reading a file that another process moves into place (#680).

On Windows a just-moved file can exist and still refuse to be opened for a
moment, so a wait for it ends when the file can be read, not when it exists.
"""

import subprocess
from pathlib import Path

POLL_SECONDS = 0.05


def try_read(path) -> tuple:
    """``(text, "")``, or ``(None, why)`` while ``path`` is not there or may not be opened yet."""
    try:
        return Path(path).read_text(encoding="utf-8"), ""
    except FileNotFoundError:
        return None, "is not there"
    except PermissionError:
        return None, "exists but may not be opened (permission refused)"


def wait_for_text(path: Path, proc, timeout: int) -> str:
    """The text of ``path`` once it can be read; fails after ``timeout`` s, or sooner when ``proc`` ends."""
    why, ended = "", False
    for _ in range(int(timeout / POLL_SECONDS)):
        text, why = try_read(path)
        if text is not None:
            return text
        if ended:  # that was the last look, for what it wrote just before its end
            break
        try:
            proc.wait(timeout=POLL_SECONDS)
            ended = True
        except subprocess.TimeoutExpired:  # still running
            pass
    raise AssertionError(f"the stand-in's {path.name} {why}")
