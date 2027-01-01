# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A machine's log, sent only when an admin asks (#895).

The manager never connects to a machine: a request waits in the machine's
``WorkerLog`` row and rides in the answer to its heartbeats until the
machine posts its newest lines.  Each request is answered once; one nobody
answered ends after ``REQUEST_OPEN``.  Asking and answering both lock the
Worker row first, so of two admins who ask at once the second joins the
first one's request, and an answer never meets a request half made.
"""

import logging
import math
import threading
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from shared.log_lines import newest_that_fit

from ..constants import WORKER_STALENESS_SECONDS
from ..models import Worker, WorkerLog
from ..refusals import Refusal
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)

REQUEST_OPEN = timedelta(minutes=5)
REQUEST_EVERY = timedelta(seconds=10)
COPY_KEPT = timedelta(hours=24)
# An open page asks and reads every few seconds: one line in the log for each time a user looks, not for each round.
NOTED_AGAIN_AFTER = timedelta(minutes=10)

NONE, WAITING, HERE, OFFLINE, TOO_OLD = 'none', 'waiting', 'here', 'offline', 'too_old'
STATES = (NONE, WAITING, HERE, OFFLINE, TOO_OLD)
_CANNOT = {
    OFFLINE: "This machine is offline.",
    TOO_OLD: "Update Sethlans on this machine to see its log.",
}


_noted = {}  # (what, worker pk, user pk) -> when it last happened; of this process, a restart only notes once more
_noted_lock = threading.Lock()


def _note(what, worker_pk, user_pk):
    """Log that a user ``what`` a machine's log, unless the same happened within ``NOTED_AGAIN_AFTER``."""
    now, key = timezone.now(), (what, worker_pk, user_pk)
    with _noted_lock:
        for old in [other for other, when in _noted.items() if not timedelta(0) <= now - when < NOTED_AGAIN_AFTER]:
            del _noted[old]
        known = key in _noted
        _noted[key] = now
    if not known:
        logger.info("User id=%s %s the log of worker id=%s.", user_pk, what, worker_pk)


def _since(moment, now):
    """The time from ``moment`` to ``now``; ``None`` for no moment, and for one in the future (the clock was set back)."""
    return now - moment if moment is not None and moment <= now else None


def _is_open(copy, now):
    """Whether the request in ``copy`` still waits for its answer."""
    if copy is None or copy.request_id is None:
        return False
    age = _since(copy.requested_at, now)
    return age is not None and age < REQUEST_OPEN


def _cannot_send(worker, now):
    """``OFFLINE`` or ``TOO_OLD`` when ``worker`` cannot answer a request now, else ``None``."""
    if worker.last_seen < now - timedelta(seconds=WORKER_STALENESS_SECONDS):
        return OFFLINE
    return None if worker.can_send_log else TOO_OLD


def _request_of(worker_pk):
    """The row without its lines, which only :func:`read` needs."""
    return WorkerLog.objects.filter(worker_id=worker_pk).defer('lines').first()


def ask(worker_pk, user_pk):
    """Ask for the log, or join the request that is open; return when that was asked, ``None`` for no such worker.

    Raises :class:`Refusal`: 409 when the machine cannot answer, 429 when it was asked a moment ago.
    """
    with transaction.atomic():
        worker = lock_own_rows(Worker.objects).filter(pk=worker_pk).first()
        if worker is None:
            return None
        now = timezone.now()  # after the wait for the lock: a request made meanwhile is not in the future
        cannot = _cannot_send(worker, now)
        if cannot is not None:
            raise Refusal(409, cannot, _CANNOT[cannot])
        copy = _request_of(worker_pk)
        joined = _is_open(copy, now)
        if not joined:
            _make_request(worker, copy, user_pk, now)
    if not joined:
        _note("asked for", worker_pk, user_pk)
    elif copy.requested_by != user_pk:
        _note("joined the open request for", worker_pk, user_pk)
    return copy.requested_at if joined else now


def _make_request(worker, copy, user_pk, now):
    """Store a new request in the locked machine's row; 429 when the last one was made a moment ago."""
    age = _since(copy.requested_at, now) if copy is not None else None
    if age is not None and age < REQUEST_EVERY:
        refusal = Refusal(429, 'asked_just_now', "This machine was asked for its log a moment ago.")
        refusal.wait = math.ceil((REQUEST_EVERY - age).total_seconds())  # DRF's Retry-After
        raise refusal
    request = {'request_id': uuid.uuid4(), 'requested_at': now, 'requested_by': user_pk}
    if copy is None:
        WorkerLog.objects.create(worker=worker, **request)
    else:
        WorkerLog.objects.filter(pk=copy.pk).update(**request)


def answer_fields(worker):
    """The heartbeat answer's ``log_request``; nothing while no request is open."""
    if not worker.can_send_log:
        return {}
    copy = _request_of(worker.pk)
    if not _is_open(copy, timezone.now()):
        return {}
    return {'log_request': {'id': str(copy.request_id), 'user_id': copy.requested_by}}


def store(worker_pk, request_id, lines, cut):
    """Keep the ``lines`` a machine sent, masked once more; return whether ``request_id`` was its open request.

    ``lines`` passed ``shared.log_lines.check_lines``.
    """
    lines, more = newest_that_fit(reversed(lines))
    with transaction.atomic():
        if lock_own_rows(Worker.objects).filter(pk=worker_pk).first() is None:
            return False
        now = timezone.now()
        copy = _request_of(worker_pk)
        if not _is_open(copy, now) or copy.request_id != request_id:
            return False
        WorkerLog.objects.filter(pk=copy.pk).update(request_id=None, received_at=now, cut=cut or more, lines=lines)
    return True


def read(worker, user_pk):
    """What the page shows: the state, the times and the last copy, whatever the state."""
    copy = WorkerLog.objects.filter(worker_id=worker.pk).first() or WorkerLog()
    now = timezone.now()
    if copy.received_at is not None:
        _note("read", worker.pk, user_pk)
    state = _cannot_send(worker, now)
    if state is None and _is_open(copy, now):
        state = WAITING
    if state is None:
        state = HERE if copy.received_at is not None else NONE
    return {'state': state, 'requested_at': copy.requested_at, 'received_at': copy.received_at,
            'cut': copy.cut, 'lines': copy.lines}


def remove_old_copies(now=None):
    """Remove the copies older than ``COPY_KEPT``; return how many.  An open request stays."""
    return WorkerLog.objects.filter(received_at__lt=(now or timezone.now()) - COPY_KEPT).update(
        received_at=None, cut=False, lines=[])
