# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
An admin shuts Sethlans down in the web app (#887).

:func:`ask` starts the manager's own stop, the one a stop signal starts, from
a daemon thread, so the answer reaches the browser first:

* under the launcher (it names a request file, ``shared.manager_shutdown``)
  the file is created, and the manager goes on serving until the launcher
  has stopped this computer's worker and removes the file. It never waits
  longer than :data:`LAUNCHER_LIMIT_SECONDS`;
* otherwise (started by hand, ``--dev``, or the file cannot be written) it
  stops after :data:`ANSWER_SECONDS`.

:func:`exit_code` is what the process then ends with. Under the launcher that
is ``EXIT_SHUT_DOWN``, and only after :func:`ask`. A manager started by hand
ends with 0: nothing went wrong, and no supervisor should start it again.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from shared.manager_exit_codes import EXIT_SHUT_DOWN
from shared.manager_shutdown import REQUEST_FILE_ENV
from shared.stop_limits import WEB_SHUTDOWN_LIMIT_SECONDS as LAUNCHER_LIMIT_SECONDS

logger = logging.getLogger(__name__)

ANSWER_SECONDS = 0.5
POLL_SECONDS = 0.1

_lock = threading.Lock()  # guards _asked
_asked = False
_request_file: Optional[Path] = None  # set once at start, before any request


def take_request_file() -> None:
    """Read the launcher's request file at start; nothing the manager starts inherits its name."""
    global _request_file
    raw = os.environ.pop(REQUEST_FILE_ENV, "")
    _request_file = Path(raw) if raw else None


def ask(stop: Callable[[], None]) -> None:
    """Stop the manager by calling ``stop`` once it may; a second request changes nothing."""
    global _asked
    with _lock:
        if _asked:
            return
        _asked = True
    told = _tell_launcher()
    threading.Thread(target=_stop_when_due, args=(stop, told), name="web-shutdown", daemon=True).start()


def _tell_launcher() -> bool:
    if _request_file is None:
        return False
    try:
        _request_file.touch()
    except OSError as exc:  # the exit code still tells it
        logger.warning("Could not tell the launcher about the shutdown: %s", exc)
        return False
    return True


def _stop_when_due(stop: Callable[[], None], told: bool, clock=time.monotonic, sleep=time.sleep) -> None:
    started = clock()
    sleep(ANSWER_SECONDS)
    while told and _request_file.exists():
        if clock() - started >= LAUNCHER_LIMIT_SECONDS:
            logger.warning("The launcher did not take the shutdown up; stopping all the same.")
            break
        sleep(POLL_SECONDS)
    stop()


def exit_code() -> int:
    """What the manager ends with after an ordered stop (module doc)."""
    with _lock:
        return EXIT_SHUT_DOWN if _asked and _request_file is not None else 0
