# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
In ``FAILED`` because the data folder is missing: look for it, and go on once it is there (#928).

A network drive often connects only after the start, and some machines have
nobody at a screen. :func:`begin` gives a :class:`FolderWait` only when the
manager or the worker said, in its reason file, that the missing data folder
is why it ended, and that is the reason of this ``FAILED``. No other exit 13
and no unusable settings file is waited for.

Every :data:`LOOK_SECONDS` the same read-only check the child did runs
(``shared.data_folder_presence``; it reads ``sethlans.ini`` again, so a
corrected ``data_dir`` counts too). A dead network drive can block it for
minutes, so it runs on a daemon thread, one at a time, and the loop only asks
for the answer: Quit, Restart and Reset are never held up.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from launcher import components
from launcher.loop_context import LoopContext
from launcher.setup_state import clean_reason
from shared import start_failure
from shared.data_folder_presence import DataFolderMissingError, require_present

logger = logging.getLogger(__name__)

LOOK_SECONDS = 30.0
GOES_ON = "Sethlans looks for the folder and goes on by itself once it is there."

_check: Optional[threading.Thread] = None  # the one check; only the loop's thread reads or sets this


class FolderWait:
    """The wait for the data folder of ``component``; the loop asks :meth:`is_there` on each pass."""

    def __init__(self, component: str, clock: Callable[[], float]) -> None:
        self._component = component
        self._clock = clock
        self._next_look = clock() + LOOK_SECONDS
        self._there = threading.Event()

    def is_there(self) -> bool:
        """The newest answer; starts a check when one is due and none runs. Never blocks."""
        global _check
        if self._there.is_set():
            return True
        now = self._clock()
        if now >= self._next_look and (_check is None or not _check.is_alive()):
            self._next_look = now + LOOK_SECONDS
            _check = threading.Thread(target=self._look, name="data-folder-check", daemon=True)
            _check.start()
        return False

    def look_again(self) -> None:
        """The settings file was not usable when the folder was found: look again later."""
        self._there.clear()
        self._next_look = self._clock() + LOOK_SECONDS

    def _look(self) -> None:
        try:
            require_present(self._component)
        except DataFolderMissingError:
            return
        except Exception as exc:  # noqa: BLE001 - not missing: the next start says what is wrong
            logger.warning("The check for the data folder failed: %s", exc)
        self._there.set()


def begin(ctx: LoopContext, reason: str) -> Optional[FolderWait]:
    """The wait when ``reason`` is a child's word that the data folder is missing, else ``None``."""
    for component, log in (("manager", ctx.manager_log), ("worker", ctx.worker_log)):
        path = components.reason_path(log)
        if start_failure.read_waits_for(path) != start_failure.DATA_FOLDER:
            continue
        if clean_reason(start_failure.read(path) or "") == reason:
            logger.info("The data folder is missing; looking for it every %.0f s", LOOK_SECONDS)
            return FolderWait(component, ctx.clock)
    return None
