# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Follows this computer's worker for the tray (issue #708).

A daemon thread asks the worker page's ``GET /api/status`` over loopback every
5 s, as the page itself does, but only while the tray's phase has a worker
(:meth:`WorkerPoller.follow`); otherwise it asks nothing. The port is read
again for each request, so a worker started again on another port is found.

A state is one of ``worker_state``'s. An ask that failed (nobody listens, a
timeout, an HTTP error, no usable port) leaves the state as it is; the third
in a row makes it ``NOT_ANSWERING``, as does at once an answer that is not the
worker's. The next good answer shows at once.

Restart worker (:meth:`WorkerPoller.restart_asked`): the old worker keeps
answering while it stops, up to 30 s, so the state is ``STARTING`` until an
answer carries another ``boot_id``, or until ``RESTART_HOLD_SECONDS`` passed
(the launcher may have dropped the request).

Threads: the thread does no GUI work. ``_lock`` (a leaf) guards the fields
both threads use; ``state_changed`` is emitted outside it and connected as a
queued signal, and its slot reads :attr:`WorkerPoller.state`. An answer to a
request from before the last ``follow`` is dropped.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from shared.loopback_https import open_loopback
from shared.loopback_port import worker_page_port
from shared.tray import worker_state as ws

logger = logging.getLogger(__name__)

POLL_SECONDS = 5.0
HTTP_TIMEOUT_SECONDS = 1.5
FAILURES_UNTIL_NOT_ANSWERING = 3
# The worker's 30 s to stop (shared.stop_limits) and as long again to start.
RESTART_HOLD_SECONDS = 60.0
# The answer is some KiB: the running jobs, the last 20 jobs, the cards, the Blender versions. The last
# output line of each running job has no limit of its own, so this is far above the manager's 64 KiB.
MAX_STATUS_BYTES = 1024 * 1024


class WorkerPoller(QObject):
    """The worker's state, kept by a thread (module doc). Create it on the GUI thread."""

    state_changed = Signal()

    def __init__(self, clock: Callable[[], float] = time.monotonic, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._clock = clock
        self._lock = threading.Lock()
        self._wake = threading.Event()  # set after a change of _following or _stopping
        self._thread: Optional[threading.Thread] = None
        self._stopping = False
        self._following = False
        self._generation = 0  # one more at every follow() that changed something
        self._state = ws.STARTING
        self._failures = 0
        self._boot_id: Optional[str] = None  # of the last good answer
        self._hold_until: Optional[float] = None  # after Restart worker

    # ---- GUI thread ----
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="tray-worker-poller")
        self._thread.start()

    def stop(self) -> None:
        """End the thread; a request under way is not waited for here (:meth:`join`), its answer is dropped."""
        with self._lock:
            self._stopping = True
        self._wake.set()

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def follow(self, has_worker: bool) -> None:
        """Ask, at once and then every 5 s, while ``has_worker``. A change starts over from ``STARTING``."""
        with self._lock:
            if has_worker == self._following:
                return
            self._following = has_worker
            self._generation += 1
            self._state, self._failures, self._boot_id, self._hold_until = ws.STARTING, 0, None, None
        self._wake.set()

    def restart_asked(self) -> None:
        """Restart worker was clicked and the launcher will be told (module doc)."""
        with self._lock:
            self._hold_until = self._clock() + RESTART_HOLD_SECONDS
            changed = self._state != ws.STARTING
            self._state = ws.STARTING
        if changed:
            self.state_changed.emit()

    # ---- poller thread ----
    def _run(self) -> None:
        wait = None
        while True:
            self._wake.wait(wait)
            self._wake.clear()  # before the fields are read, so no change is missed
            with self._lock:
                stopping, following, generation = self._stopping, self._following, self._generation
            if stopping:
                return
            wait = POLL_SECONDS if following else None
            if following:
                self._ask(generation)

    def _ask(self, generation: int) -> None:
        state = boot_id = None
        try:
            answer = self._fetch()
            state = ws.state_from(answer)
            boot_id = answer["worker"].get("boot_id")
        except ws.WrongAnswer as exc:
            logger.debug("The worker page gave an unusable answer: %s", exc)
            state = ws.NOT_ANSWERING
        except Exception as exc:  # noqa: BLE001 - whatever it was, the worker did not answer
            logger.debug("The worker page did not answer: %s", exc)
        if self._take(generation, state, boot_id if isinstance(boot_id, str) else None):
            self.state_changed.emit()

    def _take(self, generation: int, state: Optional[str], boot_id: Optional[str]) -> bool:
        """Keep the outcome of one ask (``state`` None: it failed); True when the state changed."""
        with self._lock:
            if self._stopping or generation != self._generation:
                return False
            self._failures = self._failures + 1 if state is None else 0
            if self._hold_until is not None:
                if self._clock() < self._hold_until and boot_id in (None, self._boot_id):
                    return False  # still the old worker, or none
                self._hold_until = None
            if state is None:
                if self._failures < FAILURES_UNTIL_NOT_ANSWERING:
                    return False
                state = ws.NOT_ANSWERING
            self._boot_id = boot_id or self._boot_id
            changed = state != self._state
            self._state = state
            return changed

    def _fetch(self):
        """The decoded answer; ``WrongAnswer`` when one came that is not the worker's."""
        url = f"https://127.0.0.1:{worker_page_port()}/api/status"
        try:
            with open_loopback(url, HTTP_TIMEOUT_SECONDS) as response:
                raw = response.read(MAX_STATUS_BYTES + 1)
        except urllib.error.HTTPError as exc:
            exc.close()
            if 300 <= exc.code < 400:
                raise ws.WrongAnswer(f"HTTP {exc.code}") from None
            raise  # Caddy's 502 while the worker behind it starts or stops
        if len(raw) > MAX_STATUS_BYTES:
            raise ws.WrongAnswer(f"larger than {MAX_STATUS_BYTES} bytes")
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise ws.WrongAnswer("not JSON") from None
