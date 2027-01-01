# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The thread that looks upload credentials up (issue #592).

Waitress has one network thread for every connection, so a database
lookup there holds up all of them. The network thread therefore hands
the lookup to an :class:`UploadGate` and carries on; one gate thread,
with its own database connection, runs the lookups in order, one at a
time.

Who does what:

* Network thread: :meth:`UploadGate.begin` (judge the headers, queue the
  lookup), :meth:`UploadGate.settled` (is there an answer yet?),
  :meth:`UploadGate.no_room` (the free space for an accepted body),
  :meth:`UploadGate.cancel` (the connection is gone).
* Gate thread: :meth:`UploadGate.run_next`. It writes its answer into the
  :class:`Check` (:meth:`UploadGate.answer`) and wakes the network loop.
  It never touches a connection, a parser or a socket.
* Any thread: :meth:`UploadGate.stop`.

Limits: at most :data:`MAX_WAITING` lookups wait (more: 503 at once), and
a request waits at most :data:`CHECK_SECONDS` (then 503). The network
thread applies that time limit itself, so it holds while a lookup hangs.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque

from sethlans_manager import disk_reserve, upload_auth
from sethlans_manager.upload_refusals import too_busy

logger = logging.getLogger(__name__)

MAX_WAITING = 64
CHECK_SECONDS = 5.0


class Check:
    """One request's lookup and, once ``answered``, its ``error`` (``None``: accepted)."""

    def __init__(self, lookup, deadline: float):
        self.lookup, self.deadline = lookup, deadline
        self.answered = False
        self.error = None


class UploadGate:
    """The queue of waiting checks of one listener, and the thread that works it off.

    :param wake: wakes the network loop; called on the gate thread.
    :param judge: for the start self-test; default ``upload_auth.judge_headers``.
    :param room: for the start self-test; default ``disk_reserve.body_refusal``.
    :param run_thread: False: nothing starts a thread, the caller works the queue off.
    """

    def __init__(self, wake, *, judge=None, room=None, clock=time.monotonic, seconds: float = CHECK_SECONDS,
                 max_waiting: int = MAX_WAITING, run_thread: bool = True):
        self._wake, self._judge, self.clock = wake, judge, clock
        self._room = room
        self.seconds, self.max_waiting, self._run_thread = seconds, max_waiting, run_thread
        self._changed = threading.Condition()  # guards the queue, the checks and ``stopped``
        self._queue = deque()
        self.thread = None
        self.stopped = False

    # Network thread

    def begin(self, path: str, headers: dict):
        """``(error, check)`` for a large body: an error to answer now, a check
        to wait for, or ``(None, None)`` when the body may be read. Never raises."""
        error, lookup = (self._judge or upload_auth.judge_headers)(path, headers)
        if lookup is None:
            return error, None
        with self._changed:
            if self.stopped or len(self._queue) >= self.max_waiting:
                return too_busy(), None
            try:
                self._ensure_thread()
            except RuntimeError:  # the system has no thread to give
                logger.exception("The upload check could not start its thread")
                return too_busy(), None
            check = Check(lookup, self.clock() + self.seconds)
            self._queue.append(check)
            self._changed.notify()
        return None, check

    def no_room(self, path: str, size: int):
        """The error when the disk has no room for ``size`` more bytes of a body, else ``None``. Never raises."""
        return (self._room or disk_reserve.body_refusal)(path, size)

    def _ensure_thread(self) -> None:
        if self._run_thread and (self.thread is None or not self.thread.is_alive()):
            # A daemon: a lookup that hangs must not keep the process alive.
            thread = threading.Thread(target=self._run, name='upload-gate', daemon=True)
            thread.start()
            self.thread = thread

    def settled(self, check: Check) -> bool:
        """True once *check* has its answer; past the time limit the answer is 503."""
        with self._changed:
            if not check.answered and self.clock() >= check.deadline:
                self._drop(check)
                check.error = too_busy()
            return check.answered

    def cancel(self, check: Check) -> None:
        """Nobody waits for *check* any more: free its place; a late answer is dropped."""
        with self._changed:
            self._drop(check)

    def _drop(self, check: Check) -> None:
        check.answered = True
        if check in self._queue:
            self._queue.remove(check)

    # Any thread

    def stop(self) -> None:
        """No more checks. The gate thread ends (after the lookup it is in), and
        does not wake the network loop again, whose trigger is about to close."""
        with self._changed:
            self.stopped = True
            self._queue.clear()
            self._changed.notify_all()

    # Gate thread

    def _run(self) -> None:
        try:
            while self.run_next():
                pass
        finally:
            upload_auth.close_connections()

    def run_next(self) -> bool:
        """Wait for one check, look it up and hand the answer over; False once stopped."""
        with self._changed:
            while not self._queue and not self.stopped:
                self._changed.wait()
            if self.stopped:
                return False
            check = self._queue.popleft()
        self.answer(check, upload_auth.run_lookup(check.lookup))
        return True

    def answer(self, check: Check, error) -> None:
        """Hand *error* (``None``: accepted) over to the network thread.

        The wake-up is inside the lock: after ``stop`` the trigger may be closed.
        """
        with self._changed:
            if self.stopped or check.answered:
                return
            check.error, check.answered = error, True
            self._wake_loop()

    def _wake_loop(self) -> None:
        try:
            self._wake()
        except Exception:  # noqa: BLE001 - the loop finds the answer at its next pass, within a second
            logger.exception("The network loop could not be woken for an upload check")
