# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A finished result is kept and sent again while the manager is away (issue #897).

The calls that carry a result try three times within seconds. When that was
not enough they return a :class:`TryAgain` (as their answer, or in the
``try_again`` of a ``PilotReport``), and :class:`Window` repeats the call.

**Sent again:** no connection, a timeout, an answer that broke off, a 5xx
(Caddy answers 502 while the manager behind it restarts) and a 429.
**Final:** every other answer. A 409 says that the job is no longer ours
(cancelled, queued again, or the report had arrived and only its answer was
lost); the claim generation keeps a late result from counting for a newer try.

**How long:** ``KEEP_SECONDS`` from the first failure, with the pauses of
``PAUSES_SECONDS``, or what the manager asks for (``Retry-After``). Each answer
starts the time anew for the job's next call; once it is used up, the
next call is made only once. A stop of the worker ends a pause at once
(:class:`SendingStopped`): the caller hands the job back.

**The manager's disk is full** (507, also when the upload only broke off for
it, ``room_question``): a person has to free space, so the result is kept for
``KEEP_FULL_SECONDS`` from the first failure, and then the caller hands the
job back (:class:`ManagerFull`): the render was good, so it is no failed try.
An hour gives that person time; longer would only hide the reason, which the
manager shows with the job once it is back in the queue.

**Jobs given back** (:meth:`Window.hand_back`, issue #920): one that gives way to a person or
the working hours, an Unreal job ended for low main memory, and a finished one
whose result found no room. The manager counts none of them
as a failed try, but it would count the job left behind when the hand-back does
not arrive. It has ``KEEP_SECONDS`` of its own, never the hour: it stores
nothing, so a full disk does not matter to it. A stop during that wait allows
one last round of the call's own quick tries and nothing more.

**Not kept:** the memory report of an Unreal job has only its quick tries. So do
the hand-backs at a stop of the worker, which has no time to wait, and those
that count as a failed try anyway: the manager's reconciliation gives the same.

**The manager leaves the job alone meanwhile:** its id stays in the
heartbeat's ``active_job_ids`` until the job thread ends, so the live
reconciliation skips it, and after a restart the manager waits for the
workers' heartbeats before it calls one offline. Only a worker that the
running manager has not heard for its staleness limit loses the job; the
result is then refused with 409.

**What it holds:** nothing in memory, the file is read again for every call.
Files cannot pile up: no job can be claimed while the manager is away, and
with ``MAX_WAITING`` results waiting (a manager that answers, but takes no
results) ``agent_loop`` asks for no more jobs.
"""
import logging
import threading
import time
from typing import Callable, Optional

import requests

from sethlans_worker_agent import room_question

logger = logging.getLogger(__name__)

KEEP_SECONDS = 600
KEEP_FULL_SECONDS = 3600
PAUSES_SECONDS = (5, 10, 20, 30)  # the last one is repeated
MAX_ASKED_SECONDS = 60  # the longest pause a ``Retry-After`` can ask for
MAX_WAITING = 4
TOO_MANY_REQUESTS = 429
RESULT, HAND_BACK = 'result', 'hand-back'  # what a window sends
_STEP_SECONDS = 0.25  # how soon a pause sees a stop

_BROKEN = (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.ChunkedEncodingError)

_waiting = set()  # the windows with a result that waits
_waiting_lock = threading.Lock()  # leaf lock


class SendingStopped(Exception):
    """The worker stops, or the job was taken away, while its result waited for the manager.

    ``waited``: a pause had begun, so the last call is not the one that has just failed.
    """

    def __init__(self, waited: bool = False):
        self.waited = waited
        super().__init__()


class ManagerFull(Exception):
    """The manager's disk had no room for the result for all of ``KEEP_FULL_SECONDS``."""


class TryAgain:
    """Instead of an answer: the manager could not be reached or could not take it now. False, like a failed call."""

    def __init__(self, reason: str, asked: Optional[int] = None, full: bool = False):
        self.reason, self.asked, self.full = reason, asked, full

    def __bool__(self):
        return False


def after_answer(response, final=None):
    """``TryAgain`` (false, so compare it with ``final``) for an answer that may be another one later, else ``final``."""
    code = response.status_code
    if code < 500 and code != TOO_MANY_REQUESTS:
        return final
    asked = getattr(response, 'headers', {}).get('Retry-After')
    usable = isinstance(asked, str) and asked.isascii() and asked.isdigit() and len(asked) < 9
    full = code == room_question.NO_ROOM
    return TryAgain("its disk is full" if full else f"HTTP {code}",
                    min(max(int(asked), 1), MAX_ASKED_SECONDS) if usable else None, full)


def after_error(exc: BaseException, final=None):
    """``TryAgain`` when the request did not get through or its answer was lost, else ``final``."""
    if not isinstance(exc, _BROKEN):
        return final
    refused = room_question.refusal(exc)
    return TryAgain(type(exc).__name__) if refused is None else after_answer(refused)


def claims_must_wait() -> bool:
    """True while so many results wait for the manager that another job would only add one more."""
    with _waiting_lock:
        return len(_waiting) >= MAX_WAITING


class Window:
    """The time in which one job's result is sent again; used by the job's own thread only."""

    def __init__(self, job_id, stopped: Callable[[], bool], keep_seconds: float = KEEP_SECONDS,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self._job_id, self._stopped, self._keep = job_id, stopped, keep_seconds
        self._clock, self._sleep = clock, sleep
        self._since: Optional[float] = None  # the first failure since the last answer
        self._pauses = 0
        self._full = False  # the manager said so since the last answer

    def hand_back(self, send: Callable):
        """:meth:`until_answered` for the call that gives the job back, with its own time.

        Never raises ``SendingStopped`` or ``ManagerFull``.

        Sent twice it is still one hand-back: the manager answers 409 once the job is not rendering under this claim.
        """
        self._since, self._pauses, self._full = None, 0, False
        try:
            return self.until_answered(send, HAND_BACK)
        except SendingStopped as stop:
            return send() if stop.waited else None

    def until_answered(self, send: Callable, what: str = RESULT):
        """What ``send()`` returns once the manager answered, or its last ``TryAgain`` when the time is used up.

        Raises ``SendingStopped`` when a stop comes during the wait, ``ManagerFull`` instead of
        returning when the manager's disk was full.
        """
        try:
            while True:
                result = send()
                again = result if isinstance(result, TryAgain) else getattr(result, 'try_again', None)
                if not isinstance(again, TryAgain):
                    self._answered()
                    return result
                if not self._pause(again, what):
                    return result
        finally:
            with _waiting_lock:
                _waiting.discard(self)

    def _answered(self) -> None:
        if self._since is not None:
            logger.info("The manager answered again for job %s after %d s.", self._job_id, self._clock() - self._since)
        self._since, self._pauses, self._full = None, 0, False

    def _pause(self, again: TryAgain, what: str) -> bool:
        """Wait before the next call; ``False`` when the time is used up."""
        now = self._clock()
        full = again.full and what == RESULT
        news = self._since is None or full and not self._full
        self._since = now if self._since is None else self._since
        self._full = self._full or full
        keep = KEEP_FULL_SECONDS if self._full and self._keep else self._keep
        if news and keep:
            logger.warning("The manager does not take the %s of job %s (%s). It is kept and sent again for up "
                           "to %d minutes.", what, self._job_id, again.reason, keep // 60)
        end = self._since + keep
        if self._stopped():  # also at the very end of the time: the job is handed back, not reported as failed
            raise SendingStopped()
        if now >= end:
            if self._full:
                raise ManagerFull()
            return False
        with _waiting_lock:
            _waiting.add(self)
        pause = again.asked or PAUSES_SECONDS[min(self._pauses, len(PAUSES_SECONDS) - 1)]
        self._pauses += 1
        until = min(now + pause, end)
        while not self._stopped():
            left = until - self._clock()
            if left <= 0:
                return True
            self._sleep(min(left, _STEP_SECONDS))
        raise SendingStopped(waited=True)


def once(job_id) -> Window:
    """A window that waits for nothing: one call."""
    return Window(job_id, lambda: False, keep_seconds=0)
