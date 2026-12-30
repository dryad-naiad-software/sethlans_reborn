# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Workers list's ``benchmark_display`` (BM-16): one item per current live device of a worker.

The shape is the OpenAPI item serializer; :func:`display_items` fills it from the worker's prefetched
benchmark rows and the farm's fastest figures (``services.farm_speeds.farm_speeds``).  Nothing here
reads the database.
"""

from rest_framework import serializers

from ..models import BenchmarkStatus
from ..services.farm_speeds import CPU_KEY, device_class, is_current, live_devices


class WorkerBenchmarkItemSerializer(serializers.Serializer):
    """One live device of a worker and its current benchmark row (BM-16, BM-17)."""

    device_key = serializers.CharField(help_text="'cpu' or the card key.")
    device_name = serializers.CharField(allow_null=True, help_text="The card's name, or the CPU name.")
    settings_reported = serializers.BooleanField(
        help_text="False while the worker has not reported its benchmark settings (BM-19): no row is "
                  "current then, and every item reads 'benchmark settings not reported'.")
    status = serializers.ChoiceField(
        choices=BenchmarkStatus.choices, allow_null=True,
        help_text="Null when the device has no current row (not run yet).")
    seconds = serializers.FloatField(allow_null=True, help_text="Frame time in seconds, a CPU's scaled to a card's samples.")
    relative = serializers.FloatField(
        allow_null=True,
        help_text="seconds / the fastest current seconds of the same class (GPU or CPU) over online "
                  "workers; 1.0 is the fastest. Null for a failed row, no row or no figure.")
    backend = serializers.CharField(allow_null=True)
    threads = serializers.IntegerField(allow_null=True)
    blender_version = serializers.CharField(allow_null=True)
    measured_at = serializers.DateTimeField(allow_null=True)
    error = serializers.CharField(allow_null=True)


def _card_names(worker):
    """``[(key, name)]`` of the stored cards, in the stored order."""
    status = worker.card_status if isinstance(worker.card_status, dict) else {}
    cards = status.get('cards')
    return [(card.get('key'), card.get('name')) for card in cards if isinstance(card, dict)] \
        if isinstance(cards, list) else []


def _item(worker, key, name, row, fastest):
    done = row is not None and row.status == BenchmarkStatus.DONE
    figure = fastest.get(device_class(key))
    return {
        'device_key': key, 'device_name': name, 'settings_reported': bool(worker.benchmark_settings_sig),
        'status': row.status if row else None,
        'seconds': row.seconds if row else None,
        'relative': row.seconds / figure if done and figure else None,
        'backend': row.backend if row else None,
        'threads': row.threads if row else None,
        'blender_version': row.blender_version if row else None,
        'measured_at': row.measured_at if row else None,
        'error': (row.error or None) if row else None,
    }


def display_items(worker, farm_speeds):
    """The worker's items (BM-16): its live devices, each with its current row, else ``status`` null.

    Uses ``worker.benchmarks.all()``, which the Workers list prefetches.
    """
    live = live_devices(worker)
    rows = {row.device_key: row for row in worker.benchmarks.all() if is_current(row, worker, live)}
    fastest = farm_speeds.get('fastest', {})
    names = dict(_card_names(worker))
    items = [_item(worker, key, names.get(key), rows.get(key), fastest) for key in live if key != CPU_KEY]
    if CPU_KEY in live:
        items.append(_item(worker, CPU_KEY, worker.cpu_name or None, rows.get(CPU_KEY), fastest))
    return items
