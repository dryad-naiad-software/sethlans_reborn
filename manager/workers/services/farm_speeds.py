# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which benchmark rows are current, and the farm's current figures (BM-16, BM-17).

A row is **current** while its device and the worker's compute settings are
still the ones it measured:

* its ``settings_sig`` equals the worker's stored ``benchmark_settings_sig``,
  and that value is not blank;
* a card key: the stored card is ticked, ``ok``, usable by Blender, and its
  identity (:func:`stored_device_identity`) equals the row's ``identity``;
* ``cpu``: the stored method is ``cpu`` or ``cpu_gpu`` and the stored
  ``cpu_name`` equals the ``identity``.

Everything fails closed: a blank signature, a missing report or a missing
method makes no row current.  Every current ``done`` row is compared with
every other, whatever Blender version made it (the benchmark measures a
machine's overall speed and is never re-run for a new Blender version).
"""

from shared.benchmark_identity import device_identity

from ..models import BenchmarkStatus, DeviceBenchmark
from ..worker_states import online_q

CPU_KEY = 'cpu'
_CPU_METHODS = ('cpu', 'cpu_gpu')
CLASS_CPU = 'cpu'
CLASS_GPU = 'gpu'


def _identity_of(card):
    """The benchmark identity of a stored card entry (``None`` when it has none)."""
    return device_identity(card.get('key'), card.get('vendor_id'), card.get('device_id'),
                           card.get('revision_id'), card.get('name'))


def stored_device_identity(worker, card_key):
    """The benchmark identity of the worker's stored card ``card_key``, else ``None`` (BM-2, BM-13).

    A card kind for a PCI card, ``apple:<name>`` for the Apple GPU; a card with no identity never matches.
    """
    status = worker.card_status if isinstance(worker.card_status, dict) else {}
    cards = status.get('cards')
    for card in cards if isinstance(cards, list) else ():
        if isinstance(card, dict) and card.get('key') == card_key:
            return _identity_of(card)
    return None


def live_devices(worker):
    """``{device_key: identity}`` of the worker's stored, usable devices (BM-1, BM-17)."""
    status = worker.card_status if isinstance(worker.card_status, dict) else {}
    devices = {}
    cards = status.get('cards')
    for card in cards if isinstance(cards, list) else ():
        if not isinstance(card, dict):
            continue
        key = card.get('key')
        if (isinstance(key, str) and card.get('ticked') is True and card.get('state') == 'ok'
                and card.get('blender') is True):
            identity = _identity_of(card)
            if identity is not None:
                devices[key] = identity
    if status.get('method') in _CPU_METHODS:
        devices[CPU_KEY] = worker.cpu_name
    return devices


def is_current(row, worker, live=None):
    """Whether ``row`` (a :class:`DeviceBenchmark` of ``worker``) is current (BM-17); ``live`` skips a re-read."""
    if not worker.benchmark_settings_sig or row.settings_sig != worker.benchmark_settings_sig:
        return False
    live = live_devices(worker) if live is None else live
    return live.get(row.device_key) == row.identity


def current_done_rows(extra=None):
    """Every current ``done`` row: one query, "current" decided in Python (BM-16, BM-17).

    ``extra`` is an optional ``Q`` on the rows (the display passes the online filter).
    ``card_status`` is JSON, so the database cannot tell; each worker's live devices are read once.
    """
    lives = {}
    rows = []
    queryset = DeviceBenchmark.objects.filter(status=BenchmarkStatus.DONE)
    if extra is not None:
        queryset = queryset.filter(extra)
    for row in queryset.select_related('worker'):
        if row.worker_id not in lives:
            lives[row.worker_id] = live_devices(row.worker)
        live = lives[row.worker_id]
        if is_current(row, row.worker, live):
            rows.append(row)
    return rows


def device_class(device_key):
    """``cpu`` for the CPU device, else ``gpu`` (the two classes a figure is compared in)."""
    return CLASS_CPU if device_key == CPU_KEY else CLASS_GPU


def farm_speeds(now):
    """The farm's fastest current seconds per class, over every online worker (BM-16).

    Online (``worker_states.online_q``), not available: the display shows measured speed and does not
    change with a worker's hold.  Returns ``{'fastest': {'cpu': seconds, 'gpu': seconds}}``; a class
    nobody has measured is absent.
    """
    fastest = {}
    for row in current_done_rows(online_q(now, 'worker__')):
        key = device_class(row.device_key)
        fastest[key] = min(row.seconds, fastest.get(key, row.seconds))
    return {'fastest': fastest}
