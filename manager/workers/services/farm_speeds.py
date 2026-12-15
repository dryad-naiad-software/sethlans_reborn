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


# The fields the current check and the entries read: a deferred one would cost a query per row.
_LIGHT_FIELDS = ('worker', 'device_key', 'identity', 'settings_sig', 'seconds',
                 'worker__card_status', 'worker__cpu_name', 'worker__benchmark_settings_sig')


def current_done_rows(extra=None, light=False):
    """Every current ``done`` row: one query, "current" decided in Python (BM-16, BM-17).

    ``extra`` is an optional ``Q`` on the rows (the display passes the online filter).
    ``card_status`` is JSON, so the database cannot tell; each worker's live devices are read once.
    ``light`` loads only the fields the check reads (the tail rule's poll path).
    """
    lives = {}
    rows = []
    queryset = DeviceBenchmark.objects.filter(status=BenchmarkStatus.DONE)
    if extra is not None:
        queryset = queryset.filter(extra)
    queryset = queryset.select_related('worker')
    if light:
        queryset = queryset.only(*_LIGHT_FIELDS)
    for row in queryset:
        if row.worker_id not in lives:
            lives[row.worker_id] = live_devices(row.worker)
        live = lives[row.worker_id]
        if is_current(row, row.worker, live):
            rows.append(row)
    return rows


def device_class(device_key):
    """``cpu`` for the CPU device, else ``gpu`` (the two classes a figure is compared in)."""
    return CLASS_CPU if device_key == CPU_KEY else CLASS_GPU


def combined_figure(seconds_by_key, keys):
    """The combined slot's seconds, ``1 / sum(1 / s_i)``; ``None`` when any card of it has no current ``done`` row (BM-12)."""
    figures = [seconds_by_key.get(key) for key in keys]
    if not figures or any(not figure for figure in figures):
        return None
    return 1 / sum(1 / figure for figure in figures)


def _entries(worker_id, worker, seconds_by_key):
    """``[(worker_id, device_key, class, seconds)]``: a card each in split mode, one combined slot, and ``cpu`` (TL-3)."""
    entries = []
    if CPU_KEY in seconds_by_key:
        entries.append((worker_id, CPU_KEY, CLASS_CPU, seconds_by_key[CPU_KEY]))
    cards = sorted(key for key in live_devices(worker) if key != CPU_KEY)
    status = worker.card_status if isinstance(worker.card_status, dict) else {}
    if status.get('gpu_mode') == 'combined' and len(cards) > 1:
        figure = combined_figure(seconds_by_key, cards)
        if figure is not None:
            entries.append((worker_id, '+'.join(cards), CLASS_GPU, figure))
    else:
        entries.extend((worker_id, key, CLASS_GPU, seconds_by_key[key]) for key in cards if key in seconds_by_key)
    return entries


def farm_speeds(worker_q, light=False):
    """The farm's current figures over the workers ``worker_q`` selects: one query (BM-16, TL-3).

    ``worker_q`` is a ``Q`` on the rows with the ``worker__`` prefix: the display passes
    ``online_q(now, 'worker__')`` (measured speed, unchanged by a worker's hold); the tail rule passes
    ``available_q(now, 'worker__') | Q(worker=poller)`` with ``light=True``.  Returns:

    * ``fastest``: ``{class: seconds}``, the smallest current figure per class over the rows (the
      display, BM-16); a class nobody has measured is absent;
    * ``slot_fastest``: the same over ``entries`` (a combined slot counts once, at its combined figure;
      the tail rule, TL-3);
    * ``devices``: ``{worker_id: {device_key: seconds}}``, the per-device figures;
    * ``entries``: ``[(worker_id, device_key, class, seconds)]``, a card each in split mode and one
      combined slot (key: its card keys joined by ``+``, figure ``1 / sum(1 / s_i)``, unknown when a
      card of it has no current row), plus ``cpu``.
    """
    fastest = {}
    devices = {}
    workers = {}
    for row in current_done_rows(worker_q, light):
        key = device_class(row.device_key)
        fastest[key] = min(row.seconds, fastest.get(key, row.seconds))
        devices.setdefault(row.worker_id, {})[row.device_key] = row.seconds
        workers[row.worker_id] = row.worker
    entries = []
    for worker_id, seconds_by_key in devices.items():
        entries.extend(_entries(worker_id, workers[worker_id], seconds_by_key))
    slot_fastest = {}
    for _worker_id, _key, kind, seconds in entries:
        slot_fastest[kind] = min(seconds, slot_fastest.get(kind, seconds))
    return {'fastest': fastest, 'slot_fastest': slot_fastest, 'devices': devices, 'entries': entries}
