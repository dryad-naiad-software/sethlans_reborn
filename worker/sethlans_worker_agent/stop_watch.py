# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher's stop request to a worker it cannot signal (issue #250).

On Windows the launcher cannot send the worker a signal it would handle, so it
names a stop file in ``SETHLANS_WORKER_STOP_FILE`` and creates it to ask for a
shutdown. A daemon thread watches for it and takes the same path as a stop
signal. Without the variable nothing is watched.
"""
import logging
import os
import threading
from typing import Callable, Optional

from shared.launcher_names import WORKER_STOP_FILE_ENV

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.2


def _watch(path: str, request_shutdown: Callable[[], None], shutdown_event: threading.Event) -> None:
    while not shutdown_event.wait(POLL_SECONDS):
        if os.path.exists(path):
            logger.info("The launcher asked the worker to stop. Initiating graceful shutdown...")
            request_shutdown()
            return


def start(request_shutdown: Callable[[], None], shutdown_event: threading.Event) -> Optional[threading.Thread]:
    """Watch for the launcher's stop file, when one was named; the thread, else ``None``.

    The variable is removed from the environment, so no child inherits it.
    """
    path = os.environ.pop(WORKER_STOP_FILE_ENV, "")
    if not path:
        return None
    thread = threading.Thread(
        target=_watch, args=(path, request_shutdown, shutdown_event), name="stop-watch", daemon=True)
    thread.start()
    return thread
