# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The rules of a worker's name request (worker management WM-NM-6), shared by
the heartbeat hook and enrollment.

A leaf module: it holds no view code.  The caller holds the Worker row lock
and the transaction; the write itself runs in a savepoint, and a taken name
is told apart from another error by re-querying, never from the error text.
"""

from django.db import IntegrityError, transaction

from shared.worker_identity import seq_is_valid  # noqa: F401 - the one seq rule, re-exported

from ..constants_worker import NotificationKind, WorkerNameRequestResult
from ..models import Notification, Worker
from .worker_names import clean_worker_name, name_key


def name_request_result(seq, result, **extra):
    """Return the ``{"seq", "result", ...}`` dict the heartbeat answer carries."""
    return {'seq': seq, 'result': WorkerNameRequestResult(result).value, **extra}


def name_taken(key, pk):
    """Return whether a row other than *pk* holds the name key."""
    return Worker.objects.filter(name_key=key).exclude(pk=pk).exists()


def raise_renamed_alert(worker, old_name, new_name):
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


def write_name(locked, seq, name):
    """Write the name in a savepoint; return the result string."""
    key = name_key(name)
    try:
        with transaction.atomic():
            Worker.objects.filter(pk=locked.pk).update(name=name, name_key=key, name_request_seq=seq)
    except IntegrityError:
        if name_taken(key, locked.pk):
            return WorkerNameRequestResult.TAKEN
        raise
    return WorkerNameRequestResult.APPLIED


def apply_to_locked(locked, seq, requested):
    """Decide the request against the locked row; return ``(result dict, new name or None)``."""
    if seq <= locked.name_request_seq:
        if seq == locked.name_request_seq:
            return name_request_result(seq, WorkerNameRequestResult.APPLIED), None
        return name_request_result(seq, WorkerNameRequestResult.STALE, name_request_seq=locked.name_request_seq), None
    name = clean_worker_name(requested)
    if name is None:
        return name_request_result(seq, WorkerNameRequestResult.INVALID), None
    if name_taken(name_key(name), locked.pk):
        return name_request_result(seq, WorkerNameRequestResult.TAKEN), None
    outcome = write_name(locked, seq, name)
    if outcome != WorkerNameRequestResult.APPLIED:
        return name_request_result(seq, outcome), None
    return name_request_result(seq, WorkerNameRequestResult.APPLIED), name
