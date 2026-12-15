# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Benchmark rows on the manager: the heartbeat answer and the report (BM-9, BM-13, BM-14).

Seconds arrive already in the 4096-sample unit (the worker scales its CPU
time), so nothing here scales.
"""

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from ..models import DeviceBenchmark, Worker
from ..serializers.worker_card_schemas import CARD_BACKENDS
from .farm_speeds import CPU_KEY, stored_device_identity
from .row_locks import lock_own_rows

CPU_BACKEND = 'CPU'
STALE_EPOCH = 'stale_epoch'
NO_IDENTITY = "This card has no benchmark identity."


class ReportRefused(Exception):
    """The report does not fit the worker's stored devices (400), or its epoch is old (409, ``stale``)."""

    def __init__(self, message, stale=False):
        super().__init__(message)
        self.message = message
        self.stale = stale


def answer_fields(worker):
    """The accepted worker's heartbeat answer fields: its rows, then its epoch (BM-14).

    The rows are read first and the epoch in a fresh query, never from the bound row: a "Run again"
    that commits between the two reads gives the old rows with the new epoch, so the worker's next run
    never starts with an epoch the report would refuse.
    """
    rows = list(DeviceBenchmark.objects.filter(worker=worker).order_by('device_key').values(
        'device_key', 'identity', 'settings_sig', 'status'))
    epoch = Worker.objects.filter(pk=worker.pk).values_list('benchmark_epoch', flat=True).first()
    return {'benchmarks': rows, 'benchmark_epoch': epoch if epoch is not None else worker.benchmark_epoch}


def _stored_cards(worker):
    cards = worker.card_status.get('cards') if isinstance(worker.card_status, dict) else None
    return cards if isinstance(cards, list) else []


def _check_device(worker, data):
    """BM-13: the device, identity and backend must be the caller's own stored ones."""
    key = data['device_key']
    if key == CPU_KEY:
        identity = worker.cpu_name
        backend_ok = data['backend'] == CPU_BACKEND
    else:
        identity = stored_device_identity(worker, key)
        backend_ok = data['backend'] in CARD_BACKENDS
    if key != CPU_KEY and identity is None:
        stored = any(isinstance(card, dict) and card.get('key') == key for card in _stored_cards(worker))
        raise ReportRefused(NO_IDENTITY if stored else "device_key is not one of this worker's cards.")
    if data['identity'] != identity:
        raise ReportRefused("identity does not match this worker's stored device.")
    if not backend_ok:
        raise ReportRefused("backend does not fit the device.")


def store_report(worker_pk, data):
    """BM-13: store one validated report for the caller's row; raise :class:`ReportRefused` on a refusal.

    Locks the Worker row, checks the device against its stored report and the epoch against its
    ``benchmark_epoch``, then replaces the device's row.
    """
    with transaction.atomic():
        worker = lock_own_rows(Worker.objects).filter(pk=worker_pk).first()
        if worker is None:
            raise ReportRefused("This worker is no longer enrolled.")
        _check_device(worker, data)
        if data['epoch'] != worker.benchmark_epoch:
            raise ReportRefused(STALE_EPOCH, stale=True)
        DeviceBenchmark.objects.update_or_create(
            worker=worker, device_key=data['device_key'],
            defaults={
                'identity': data['identity'], 'settings_sig': data['settings_sig'], 'backend': data['backend'],
                'status': data['status'], 'seconds': data['seconds'], 'threads': data['threads'],
                'blender_version': data['blender_version'], 'error': data['error'], 'measured_at': timezone.now(),
            },
        )


def rerun_benchmarks(worker_pk):
    """BM-15 "Run again": make every live device of the worker due; return the new epoch, ``None`` if it is gone.

    One transaction: the Worker row is locked, its ``benchmark_epoch`` goes up by one and its rows are
    deleted.  A report from a run that started earlier carries the old epoch and is refused (BM-13), so an
    in-flight result cannot bring back a deleted row.
    """
    with transaction.atomic():
        worker = lock_own_rows(Worker.objects).filter(pk=worker_pk).first()
        if worker is None:
            return None
        Worker.objects.filter(pk=worker_pk).update(benchmark_epoch=F('benchmark_epoch') + 1)
        DeviceBenchmark.objects.filter(worker_id=worker_pk).delete()
        return worker.benchmark_epoch + 1
