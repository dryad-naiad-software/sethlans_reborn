# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
An admin asks for the end of this machine's log (#895).

The manager never opens a connection to a machine. Every heartbeat says whether this worker may send its log
(``can_send_log``); while an admin waits for it, the answer to the heartbeat carries
``log_request: {"id", "user_id"}``. The worker then reads the newest lines of its own ``worker.log`` and
``worker.log.1`` (the request can name no file), masked, and sends them once for that id.

Reading and sending run on a thread of their own, beside the main loop. It is a daemon thread the shutdown
does not wait for. A request that comes while it is busy is not taken; the manager repeats it on the next
heartbeat as long as it is open.

The machine's log says for which user it was read, before anything is sent. It must not fill up by being read,
and an open page asks every few seconds: a user's first reading is logged at once, further ones are counted, and
the count is one line per ``NOTE_SECONDS``, written at a heartbeat, so it also comes when the page was closed. A
sending that failed adds one warning.
"""
import logging
import threading
import time
from collections import deque
from typing import Dict, List, Optional, Tuple

from sethlans_worker_agent import api_log, config
from shared.log_tail import read_log
from shared.worker_identity import is_canonical_uuid

logger = logging.getLogger(__name__)

NOTE_SECONDS = 600.0
BUSY_SECONDS = 120.0  # a sending with all its tries takes less; an older one hangs and holds back no other
MAX_RUNNING = 3
_clock = time.monotonic  # injectable (tests)

_lock = threading.Lock()  # a leaf: guards the names below, held for no call that waits
_answered: deque = deque(maxlen=32)  # the newest request ids taken; the manager has one open request at a time
_busy: Dict[str, float] = {}  # the request ids being answered -> since when
_noted: Dict[int, List] = {}  # user id -> [when its last line was written, readings since then]


def may_send_log() -> bool:
    """Whether this machine sends its log to an admin who asks. The one place for that permission."""
    return True


def add_to(payload: dict) -> None:
    """Say on every heartbeat whether this worker sends its log; one that says nothing counts as too old."""
    payload['can_send_log'] = may_send_log()


def _request_of(answer) -> Optional[Tuple[str, int]]:
    """``(id, user_id)`` of a well-formed request in the manager's answer, else None."""
    request = answer.get('log_request') if isinstance(answer, dict) else None
    if not isinstance(request, dict):
        return None
    request_id, user_id = request.get('id'), request.get('user_id')
    if not is_canonical_uuid(request_id) or type(user_id) is not int:
        return None
    return request_id, user_id


def _take(request_id: str) -> bool:
    """Take a request that is new, unless another one is being answered or too many hang."""
    with _lock:
        now = _clock()
        if (request_id in _answered or len(_busy) >= MAX_RUNNING
                or any(now - since < BUSY_SECONDS for since in _busy.values())):
            return False
        _answered.append(request_id)
        _busy[request_id] = now
        return True


def _done(request_id: str) -> None:
    """Forget this request only: a sending that hung and ends late does not free a newer one."""
    with _lock:
        _busy.pop(request_id, None)


def _note_read(user_id: int) -> None:
    """Log a user's first reading; count one that follows within ``NOTE_SECONDS`` of the last line."""
    with _lock:
        first = user_id not in _noted
        if first:
            _noted[user_id] = [_clock(), 0]
        else:
            _noted[user_id][1] += 1
    if first:
        logger.info("This machine's log was read for user %d, to be sent to the manager.", user_id)


def _log_counts() -> None:
    """Log the counts that are due; a user who read nothing more is forgotten, so the next reading is a first one."""
    due = []
    with _lock:
        now = _clock()
        for user_id, (since, count) in list(_noted.items()):
            if now - since < NOTE_SECONDS:
                continue
            if count:
                due.append((user_id, count))
                _noted[user_id] = [now, 0]
            else:
                del _noted[user_id]
    for user_id, count in due:
        logger.info("This machine's log was read again for user %d, times since the last note: %d.", user_id, count)


def _send(request_id: str, user_id: int, stop: threading.Event) -> None:
    """Read, note it, and send: the note is there however the sending ends."""
    lines, cut = read_log(config.WORKER_LOG_DIR / 'worker.log')
    _note_read(user_id)
    result = api_log.post_log({'id': request_id, 'lines': lines, 'cut': cut}, stop)
    if result.outcome != api_log.SENT:  # it may have it: the answer to a try can be lost, and the next try is then refused
        logger.warning("The manager did not confirm that it has this machine's log for user %d (%s).",
                       user_id, result.detail)


def _answer(request_id: str, user_id: int, stop: threading.Event) -> None:
    """The thread: whatever goes wrong is one warning in the log and nothing more."""
    try:
        _send(request_id, user_id, stop)
    except Exception as exc:  # noqa: BLE001 - only the kind of error: its text may name a path
        logger.warning("The log asked for by user %d could not be sent (%s).", user_id, type(exc).__name__)
    finally:
        _done(request_id)


def handle_answer(answer) -> None:
    """Start answering the request in a heartbeat answer, if there is a new one; never raises, never waits."""
    _log_counts()
    request = _request_of(answer)
    if request is None or not may_send_log():
        return
    from sethlans_worker_agent.agent_shutdown import _shutdown_event  # circular at import time
    if _shutdown_event.is_set() or not _take(request[0]):
        return
    try:
        threading.Thread(target=_answer, args=(*request, _shutdown_event), name='log-request', daemon=True).start()
    except RuntimeError as exc:  # no more threads
        _done(request[0])
        logger.warning("The log asked for by user %d could not be sent (%s).", request[1],
                       type(exc).__name__)
