# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: which benchmark rows are current, and the batch reads (BM-16, BM-17, RT-5).
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.models import Worker
from workers.services import benchmark_gate, farm_speeds

from tests.unit.manager.card_report_helpers import KEY
from .benchmark_helpers import _open_benchmark_gate, prepare, seed  # noqa: F401

pytestmark = pytest.mark.django_db


def _workers(make_worker_client, count):
    workers = []
    for index in range(count):
        worker, _client, _token = make_worker_client(f'speed-{index}')
        prepare(worker)
        workers.append(worker)
    return workers


def test_a_missing_method_makes_no_cpu_row_current(make_worker_client):
    """BM-17: a card report with no method fails closed for the cpu row."""
    (worker,) = _workers(make_worker_client, 1)
    Worker.objects.filter(pk=worker.pk).update(card_status={'cards': []})
    worker.refresh_from_db()

    assert farm_speeds.live_devices(worker) == {}


def test_the_gate_costs_a_claim_one_query(make_worker_client):
    """NF-5, BM-18: ``has_cleared_device`` adds exactly one query."""
    (worker,) = _workers(make_worker_client, 1)
    seed(worker, KEY)

    with CaptureQueriesContext(connection) as queries:
        assert benchmark_gate.has_cleared_device(worker, 'ANY')

    assert len(queries) == 1


def test_an_unknown_render_device_clears_nothing(make_worker_client):
    """BM-18: the gate fails closed for a value that is not CPU, GPU or ANY."""
    (worker,) = _workers(make_worker_client, 1)
    seed(worker, KEY)

    assert not benchmark_gate.has_cleared_device(worker, 'TPU')


def test_the_batch_gate_is_one_query_for_every_worker_and_render_device(make_worker_client):
    """RT-5: ``cleared_by_render_device`` reads the rows once for all candidates."""
    workers = _workers(make_worker_client, 4)
    seed(workers[0], 'cpu')
    seed(workers[1], KEY)
    seed(workers[2], KEY)

    with CaptureQueriesContext(connection) as queries:
        cleared = benchmark_gate.cleared_by_render_device(workers, ['CPU', 'GPU', 'ANY'])

    assert cleared == {
        'CPU': {workers[0].pk}, 'GPU': {workers[1].pk, workers[2].pk},
        'ANY': {workers[0].pk, workers[1].pk, workers[2].pk}}
    assert len(queries) == 1
    assert benchmark_gate.workers_with_cleared_device(workers, 'CPU') == {workers[0].pk}
