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
* :func:`bind_machine_id` binds the registration heartbeat's machine id to the row (WM-ID-4);
* :func:`clear_offline` clears ``offline_since`` after the ``last_seen`` save and raises "back online" (WM-AL-3);
* :func:`save_reported_fields` saves the handler's fields and tells a removed row from a real error;
* :func:`row_removed_response` is the 401 for a heartbeat whose row was removed
  while it was in flight (WM-GATE-4).
"""

import logging

from django.db import DatabaseError, IntegrityError, transaction
from rest_framework import status
from rest_framework.response import Response

from shared.worker_identity import is_canonical_uuid

from ..constants_worker import NotificationKind, WorkerApproval, WorkerHold
from ..models import Worker
from ..services.machine_ids import hash_machine_id
from ..services.name_requests import apply_to_locked, raise_renamed_alert, seq_is_valid
from ..services.row_locks import lock_own_rows
from ..services.worker_alerts import raise_worker_alert
from ..services.worker_names import name_key
from ..worker_states import eligible_q
from .heartbeat_benchmark import apply_benchmark_sig
from .heartbeat_validators import validate_software_version

logger = logging.getLogger(__name__)

_HOLDS = frozenset(WorkerHold.values)
REMOVED_DETAIL = "This worker is no longer enrolled."
REENROLL_DETAIL = "This worker's identity does not match the manager's record. Re-enroll the worker."


class WorkerRemoved(Exception):
    """The Worker row was removed while the heartbeat was in flight."""


def row_removed_response():
    """Return the 401 answer for a removed row (never a 500, WM-GATE-4)."""
    return Response(
        {"detail": REMOVED_DETAIL}, status=status.HTTP_401_UNAUTHORIZED,
        headers={'WWW-Authenticate': 'Token'},
    )


def _reenroll_response():
    """Return the 403 answer for a machine id that does not match the row (WM-ID-4)."""
    return Response({"detail": REENROLL_DETAIL}, status=status.HTTP_403_FORBIDDEN)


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


def apply_reported_state(worker, data, registration=False):
    """Set the reported ``hold``, ``hostname`` and benchmark settings signature; return the fields to save.

    ``hold`` absent or unknown is stored null (WM-PA-2).  The hostname was
    checked by ``bind_heartbeat_caller`` and is only information (WM-NM-2).
    The signature is BM-19's; it is optional on the registration heartbeat,
    and so is ``can_send_log`` (#895), which anywhere else means no when it is absent.
    """
    hold = data.get('hold')
    worker.hold = hold if isinstance(hold, str) and hold in _HOLDS else None
    worker.hostname = data['hostname']
    worker.software_version = validate_software_version(data.get('software_version'))
    fields = ['hold', 'hostname', 'software_version', *apply_benchmark_sig(worker, data, registration)]
    if 'can_send_log' in data or not registration:
        worker.can_send_log = data.get('can_send_log') is True
        fields.append('can_send_log')
    return fields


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
    if not isinstance(request, dict) or not seq_is_valid(request.get('seq')):
        logger.warning("Ignoring a malformed name request from worker id=%s.", worker.pk)
        return None
    seq = request['seq']
    with transaction.atomic():
        locked = lock_own_rows(Worker.objects).filter(pk=worker.pk).first()
        if locked is None:
            raise WorkerRemoved()
        result, new_name = apply_to_locked(locked, seq, request.get('name'))
        if new_name is not None and new_name != locked.name and locked.approval == WorkerApproval.ACCEPTED:
            raise_renamed_alert(locked, locked.name, new_name)
    worker.name = new_name or locked.name
    worker.name_key = name_key(worker.name)
    worker.name_request_seq = seq if new_name else locked.name_request_seq
    return result


def bind_machine_id(worker, data):
    """Check the registration heartbeat's ``machine_id`` against the row (WM-ID-4).

    Returns a 403 "re-enroll" ``Response`` when the id differs from the row's
    (a token copied into a fresh install), a 400 when it is not a canonical
    machine id, else ``None``.  On a row whose ``machine_id_hash`` is null it
    is set with a conditional update and re-read; an ``IntegrityError`` (the
    hash belongs to another row) is the same 403.  Absent means nothing to
    check.  The id is never logged.

    Raises:
        WorkerRemoved: the row is gone (the caller answers 401).
    """
    machine_id = data.get('machine_id')
    if machine_id is None:
        return None
    if not is_canonical_uuid(machine_id):
        return Response({"detail": "Invalid machine_id."}, status=status.HTTP_400_BAD_REQUEST)
    wanted = hash_machine_id(machine_id)
    if worker.machine_id_hash is None:
        try:
            with transaction.atomic():
                Worker.objects.filter(pk=worker.pk, machine_id_hash__isnull=True).update(machine_id_hash=wanted)
        except IntegrityError:
            return _reenroll_response()
        stored = Worker.objects.filter(pk=worker.pk).values_list('machine_id_hash', flat=True).first()
        if stored is None and not row_exists(worker):
            raise WorkerRemoved()
        worker.machine_id_hash = stored
    if worker.machine_id_hash != wanted:
        return _reenroll_response()
    return None
