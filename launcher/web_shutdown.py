# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"Shut down" in the web app is a quit of the launcher (#887).

Each manager start gets its own request file (:func:`new_request_file`), so a
file left by an earlier manager or launcher means nothing. The manager creates
it only when an admin asked for the shutdown (``shared.manager_shutdown``).

* The poll thread calls :func:`observe`: the file is there, so everything
  stops, whatever state the loop is in.
* When the manager's turn comes, :func:`let_stop` removes the file, and the
  manager stops by itself. A request that came just before the launcher
  stopped the manager for another reason (a restart) becomes a quit there, or
  when the next manager is about to start.

A Quit in the tray while this stop runs counts as the second click: everything
is killed at once, and a render is not handed back.
"""
from __future__ import annotations

import logging
import secrets
import subprocess
from pathlib import Path
from typing import Optional

from launcher import quit_state

logger = logging.getLogger(__name__)

_PATTERN = "manager-shutdown-*.request"
_MARK = "sethlans_shutdown_file"
_current: Optional[Path] = None  # the running manager's file; replaced whole, so read without a lock


def new_request_file(folder: Path) -> Path:
    """The request file of the manager about to start, in the owner-only ``folder``; old ones go."""
    global _current
    if _current is not None and _current.exists():  # asked after the stop for a restart had looked
        _quit("Shut down was asked in the web app")
    for old in Path(folder).glob(_PATTERN):
        try:
            old.unlink()
        except OSError as exc:  # its name is never used again
            logger.warning("Could not delete %s: %s", old, exc)
    _current = Path(folder) / _PATTERN.replace("*", secrets.token_hex(16))
    return _current


def mark_manager(proc: subprocess.Popen, request_file: Path) -> None:
    """Note that ``proc`` is the manager that was given ``request_file``."""
    setattr(proc, _MARK, request_file)


def _quit(why: str) -> None:
    if not quit_state.quit_requested():
        logger.info("%s; stopping", why)
    quit_state.request_quit()


def observe() -> None:
    """One look at the running manager's file; a request is a quit."""
    if _current is not None and not quit_state.quit_requested() and _current.exists():
        _quit("Shut down was asked in the web app")


def let_stop(proc: subprocess.Popen) -> bool:
    """Let a manager that was asked to shut down stop by itself; False when it was not asked."""
    request_file = getattr(proc, _MARK, None)
    if not isinstance(request_file, Path) or not request_file.exists():
        return False
    _quit("Shut down was asked in the web app")
    try:
        request_file.unlink()
    except OSError as exc:  # the caller stops it the usual way
        logger.warning("Could not delete %s: %s", request_file, exc)
        return False
    return True


def manager_ended() -> None:
    """The manager ended with the code for a shutdown by a person."""
    _quit("The manager was shut down in the web app")


def reset_for_tests() -> None:
    global _current
    _current = None
