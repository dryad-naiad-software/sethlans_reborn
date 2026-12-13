# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The heartbeat's hooks for the worker-management fields (WM-GATE-5).

Both heartbeat handlers call these, so new worker-state behaviour goes here
instead of growing ``heartbeat.py``:

* :func:`apply_reported_state` stores the reported ``hold`` and ``hostname``
  on the bound row and names the ``update_fields`` it adds.  The name is never
  among them (WM-NM-6): a handler's ``save(update_fields=...)`` must not
  overwrite a name the admin or the name hook just wrote.
* :func:`apply_name_request` applies the worker's name request in its own short
  transaction (WM-NM-6), re-reading and locking the Worker row; it holds no
  Job lock (Job, then Worker order).
* :func:`clear_offline` clears ``offline_since`` after the ``last_seen`` save and raises "back online" (WM-AL-3);
* :func:`save_reported_fields` saves the handler's fields and tells a removed row from a real error;
* :func:`row_removed_response` is the 401 for a heartbeat whose row was removed
  while it was in flight (WM-GATE-4).
"""

import logging

from django.db import DatabaseError, IntegrityError, transaction
from rest_framework import status
from rest_framework.response import Response

from ..constants_worker import (
    NotificationKind, WorkerApproval, WorkerHold, WorkerNameRequestResult,
)
from ..models import Notification, Worker
from ..services.row_locks import lock_own_rows
from ..services.worker_alerts import raise_worker_alert
from ..services.worker_names import clean_worker_name, name_key
from ..worker_states import eligible_q

logger = logging.getLogger(__name__)

MAX_SEQ = 2 ** 63 - 1
_HOLDS = frozenset(WorkerHold.values)
REMOVED_DETAIL = "This worker is no longer enrolled."


class WorkerRemoved(Exception):
    """The Worker row was removed while the heartbeat was in flight."""


def row_removed_response():
    """Return the 401 answer for a removed row (never a 500, WM-GATE-4)."""
    return Response(
        {"detail": REMOVED_DETAIL}, status=status.HTTP_401_UNAUTHORIZED,
        headers={'WWW-Authenticate': 'Token'},
    )


def row_exists(worker):
    """Return whether the caller's Worker row still exists."""
    return Worker.objects.filter(pk=worker.pk).exists()


def save_reported_fields(worker, update_fields):
    """Save ``update_fields`` of the bound row; a row removed meanwhile raises :class:`WorkerRemoved`.

    The save runs in its own savepoint, so Django's "did not affect any rows"
    cannot poison an enclosing transaction (WM-GATE-4).
    """
    try:
        with transaction.atomic():
            worker.save(update_fields=update_fields)
    except DatabaseError:
        if not row_exists(worker):
            raise WorkerRemoved() from None
        raise


def apply_reported_state(worker, data):
    """Set the reported ``hold`` and ``hostname`` on the bound row; return the fields to save.

    ``hold`` absent or unknown is stored null (WM-PA-2).  The hostname was
    checked by ``bind_heartbeat_caller`` and is only information (WM-NM-2).
    """
    hold = data.get('hold')
    worker.hold = hold if isinstance(hold, str) and hold in _HOLDS else None
    worker.hostname = data['hostname']
    return ['hold', 'hostname']


def clear_offline(worker):
    """After the ``last_seen`` save: clear ``offline_since``; alert "back online" for an eligible worker (WM-AL-3).

    Its own statement, never part of the ``last_seen`` save.  Pending and
    disabled workers clear it silently.  A database error is logged and
    retried by the next heartbeat; it never fails this one.
    """
    try:
        with transaction.atomic():
            changed = Worker.objects.filter(pk=worker.pk, offline_since__isnull=False).update(offline_since=None)
            if not changed:
                return
            row = Worker.objects.filter(eligible_q(), pk=worker.pk).values('name', 'uuid').first()
            if row is not None:
                raise_worker_alert(NotificationKind.WORKER_ONLINE, worker.pk, row['name'], row['uuid'])
    except DatabaseError:
        logger.warning("Could not clear offline_since of worker id=%s; the next heartbeat retries.",
                       worker.pk, exc_info=True)


def _valid_seq(value):
    """Return whether ``value`` is a strict JSON integer from 1 to 2^63 - 1 (WM-NM-6)."""
    return type(value) is int and 1 <= value <= MAX_SEQ


def _result(seq, result, **extra):
    return {'seq': seq, 'result': WorkerNameRequestResult(result).value, **extra}


def _name_taken(key, pk):
    return Worker.objects.filter(name_key=key).exclude(pk=pk).exists()


def _raise_renamed_alert(worker, old_name, new_name):
    """Record "<old> renamed itself to <new>", or update the open one (WM-NM-6, WM-AL-1)."""
    link = f'/workers/{worker.uuid}'
    open_alert = Notification.objects.filter(
        worker=worker, kind=NotificationKind.WORKER_RENAMED, acknowledged_at__isnull=True,
    ).order_by('pk').first()
    if open_alert is not None:
        # The open alert keeps its first previous name: it reads "<first> renamed itself to <newest>".
        merged = f'{open_alert.previous_name or old_name} renamed itself to {new_name}'
        # Still open in the predicate: an acknowledge in between must not be reopened by this update.
        updated = Notification.objects.filter(pk=open_alert.pk, acknowledged_at__isnull=True).update(
            worker_name=new_name, message=merged, link=link)
        if updated:
            return
    Notification.objects.create(
        kind=NotificationKind.WORKER_RENAMED, message=f'{old_name} renamed itself to {new_name}', worker_name=new_name,
        previous_name=old_name, link=link, worker=worker,
    )


def _write_name(locked, seq, name):
    """Write the name in a savepoint; return the result string."""
    key = name_key(name)
    try:
        with transaction.atomic():
            Worker.objects.filter(pk=locked.pk).update(name=name, name_key=key, name_request_seq=seq)
    except IntegrityError:
        if _name_taken(key, locked.pk):
            return WorkerNameRequestResult.TAKEN
        raise
    return WorkerNameRequestResult.APPLIED


def _apply_to_locked(locked, seq, requested):
    """Decide the request against the locked row; return ``(result dict, new name or None)``."""
    if seq <= locked.name_request_seq:
        if seq == locked.name_request_seq:
            return _result(seq, WorkerNameRequestResult.APPLIED), None
        return _result(seq, WorkerNameRequestResult.STALE, name_request_seq=locked.name_request_seq), None
    name = clean_worker_name(requested)
    if name is None:
        return _result(seq, WorkerNameRequestResult.INVALID), None
    if _name_taken(name_key(name), locked.pk):
        return _result(seq, WorkerNameRequestResult.TAKEN), None
    outcome = _write_name(locked, seq, name)
    if outcome != WorkerNameRequestResult.APPLIED:
        return _result(seq, outcome), None
    return _result(seq, WorkerNameRequestResult.APPLIED), name


def apply_name_request(worker, data):
    """Apply the heartbeat's ``name_request`` and return its result dict, or ``None`` (WM-NM-6).

    A malformed request (not an object, or a ``seq`` that is not a strict
    integer in range) is ignored and logged.  On an applied change the
    bound instance gets the current name, and an accepted worker's
    own rename raises the ``worker_renamed`` alert in the same transaction.

    Raises:
        WorkerRemoved: the row is gone (the caller answers 401).
    """
    request = data.get('name_request')
    if request is None:
        return None
    if not isinstance(request, dict) or not _valid_seq(request.get('seq')):
        logger.warning("Ignoring a malformed name request from worker id=%s.", worker.pk)
        return None
    seq = request['seq']
    with transaction.atomic():
        locked = lock_own_rows(Worker.objects).filter(pk=worker.pk).first()
        if locked is None:
            raise WorkerRemoved()
        result, new_name = _apply_to_locked(locked, seq, request.get('name'))
        if new_name is not None and new_name != locked.name and locked.approval == WorkerApproval.ACCEPTED:
            _raise_renamed_alert(locked, locked.name, new_name)
    worker.name = new_name or locked.name
    worker.name_key = name_key(worker.name)
    worker.name_request_seq = seq if new_name else locked.name_request_seq
    return result
