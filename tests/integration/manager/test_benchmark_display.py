# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the Workers list's speed display (BM-16, BM-17).
"""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from workers.models import Worker
from workers.serializers import WorkerAnswerSerializer, WorkerSerializer

from tests.unit.manager.card_report_helpers import KEY, KEY_2, card
from .benchmark_helpers import HEARTBEAT, _open_benchmark_gate, prepare, seed  # noqa: F401

pytestmark = pytest.mark.django_db


def _worker(make_worker_client, name, *, online=True, hold=None, **prepare_args):
    worker, _client, _token = make_worker_client(name)
    prepare(worker, **prepare_args)
    seen = timezone.now() - (timedelta(seconds=5) if online else timedelta(days=1))
    Worker.objects.filter(pk=worker.pk).update(last_seen=seen, hold=hold)
    worker.refresh_from_db()
    return worker


def _display(client):
    resp = client.get(HEARTBEAT)
    assert resp.status_code == 200
    return {entry['name'] or entry['hostname']: entry['benchmark_display'] for entry in resp.json()}


def _by_key(items):
    return {item['device_key']: item for item in items}


def test_one_item_per_live_device_with_relative_to_the_fastest(admin_client, make_worker_client):
    """BM-16: items for the live devices; null status with no row; versions compared; failed has no ratio."""
    fast = _worker(make_worker_client, 'fast', cards=[card(), card(key=KEY_2, ticked=False)])
    slow = _worker(make_worker_client, 'slow', cards=[card()])
    seed(fast, KEY, seconds=2.0, blender_version='5.0.1')
    seed(slow, KEY, seconds=3.0, blender_version='4.2.19')
    seed(slow, 'cpu', status='failed', seconds=None, error='no kernel', threads=None)
    seed(fast, KEY_2, seconds=0.5)  # an un-ticked card's row neither shows nor sets the fastest

    shown = _display(admin_client)

    fast_items, slow_items = _by_key(shown['fast']), _by_key(shown['slow'])
    assert set(fast_items) == {KEY, 'cpu'}  # the un-ticked card has no item
    assert fast_items[KEY]['relative'] == 1.0 and fast_items[KEY]['blender_version'] == '5.0.1'
    assert fast_items['cpu']['status'] is None and fast_items['cpu']['seconds'] is None
    assert slow_items[KEY]['relative'] == 1.5
    assert slow_items['cpu']['status'] == 'failed'
    assert slow_items['cpu']['relative'] is None and slow_items['cpu']['error'] == 'no kernel'
    assert all(item['settings_reported'] for item in fast_items.values())


def test_two_equal_cards_are_told_apart(admin_client, make_worker_client):
    """#893: also when only one of them is ticked; a card alone keeps its plain name."""
    _worker(make_worker_client, 'twins', cards=[card(name='RTX'), card(key=KEY_2, name='RTX', ticked=False)])
    _worker(make_worker_client, 'one', cards=[card(name='RTX')])
    shown = {name: _by_key(items)[KEY]['device_name'] for name, items in _display(admin_client).items()}
    assert shown == {'twins': f"RTX (PCI {KEY.removeprefix('pci:0000:')})", 'one': 'RTX'}


def test_cpu_and_gpu_figures_are_compared_apart(admin_client, make_worker_client):
    """BM-16: the fastest is per class; a 2 s GPU row does not make a CPU row slow."""
    quick = _worker(make_worker_client, 'quick')
    plain = _worker(make_worker_client, 'plain-cpu')
    seed(quick, KEY, seconds=2.0)
    seed(quick, 'cpu', seconds=40.0)
    seed(plain, 'cpu', seconds=80.0)

    shown = _display(admin_client)

    assert _by_key(shown['quick'])['cpu']['relative'] == 1.0 and _by_key(shown['quick'])[KEY]['relative'] == 1.0
    assert _by_key(shown['plain-cpu'])['cpu']['relative'] == 2.0


def test_a_row_of_an_old_signature_is_not_shown(admin_client, make_worker_client):
    """BM-17: a row of another settings signature is left out; the device reads as not run yet."""
    worker = _worker(make_worker_client, 'old', method='gpu')
    seed(worker, KEY, settings_sig='b' * 64)

    (item,) = _display(admin_client)['old']

    assert item['device_key'] == KEY and item['status'] is None and item['relative'] is None


def test_a_blank_stored_signature_says_the_settings_are_not_reported(admin_client, make_worker_client):
    """BM-16, BM-19: every item of the worker says its settings are not reported."""
    worker = _worker(make_worker_client, 'blank')
    seed(worker, KEY)
    Worker.objects.filter(pk=worker.pk).update(benchmark_settings_sig='')

    items = _display(admin_client)['blank']

    assert len(items) == 2
    assert all(not item['settings_reported'] and item['status'] is None for item in items)


def test_offline_workers_do_not_set_the_fastest_and_held_ones_do(admin_client, make_worker_client):
    """BM-16: the figure is the fastest over online workers; a hold does not change it."""
    held = _worker(make_worker_client, 'held', hold='paused', method='gpu')
    gone = _worker(make_worker_client, 'gone', online=False, method='gpu')
    slow = _worker(make_worker_client, 'steady', method='gpu')
    seed(held, KEY, seconds=2.0)
    seed(gone, KEY, seconds=1.0)
    seed(slow, KEY, seconds=4.0)

    shown = _display(admin_client)

    assert _by_key(shown['steady'])[KEY]['relative'] == 2.0
    assert _by_key(shown['held'])[KEY]['relative'] == 1.0
    assert _by_key(shown['gone'])[KEY]['relative'] == 0.5  # shown against the online figure


def test_the_key_is_null_outside_the_list_and_absent_from_the_answer(make_worker_client):
    """BM-16: no ``farm_speeds`` context gives null; the heartbeat answer has no such key."""
    worker = _worker(make_worker_client, 'plain')

    assert WorkerSerializer(worker).data['benchmark_display'] is None
    assert 'benchmark_display' not in WorkerAnswerSerializer(worker).data


def test_the_list_costs_the_same_queries_for_any_number_of_workers(admin_client, make_worker_client):
    """BM-16: ``farm_speeds`` and the rows are read once per response."""
    def queries():
        with CaptureQueriesContext(connection) as captured:
            assert admin_client.get(HEARTBEAT).status_code == 200
        return len(captured)

    first = _worker(make_worker_client, 'one')
    seed(first, KEY)
    seed(first, 'cpu')
    one = queries()
    for index in range(4):
        worker = _worker(make_worker_client, f'more-{index}')
        seed(worker, KEY)
        seed(worker, 'cpu', status='failed', seconds=None, error='x', threads=None)

    assert queries() == one
