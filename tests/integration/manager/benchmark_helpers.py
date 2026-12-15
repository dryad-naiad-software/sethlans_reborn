# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers for the manager benchmark tests (BM-9, BM-12 to BM-19).  Not a test module."""

import pytest

from workers.models import BenchmarkStatus, DeviceBenchmark, Worker
from workers.services.farm_speeds import stored_device_identity

from tests.unit.manager.card_report_helpers import KEY, card

SIG = 'a' * 64
CPU_NAME = 'AMD Ryzen 9 7950X'
HEARTBEAT = '/api/heartbeat/'
REPORT = '/api/heartbeat/benchmark/'


@pytest.fixture
def _open_benchmark_gate():
    """Replaces the autouse fixture of the same name: these tests use the real gate."""
    from workers.services import benchmark_gate
    assert benchmark_gate.cleared_by_render_device.__module__ == 'workers.services.benchmark_gate'
    yield


def prepare(worker, *, sig=SIG, method='cpu_gpu', cards=None):
    """Store a card report, the CPU name and the settings signature on ``worker``; return its card kind."""
    cards = [card()] if cards is None else cards
    Worker.objects.filter(pk=worker.pk).update(
        card_status={'method': method, 'gpu_mode': 'split', 'cards': cards}, cpu_name=CPU_NAME,
        benchmark_settings_sig=sig)
    worker.refresh_from_db()
    return stored_device_identity(worker, KEY)


def report(worker, device_key=KEY, **fields):
    """A valid report body for ``device_key`` of a prepared ``worker``."""
    cpu = device_key == 'cpu'
    body = {
        'device_key': device_key, 'identity': CPU_NAME if cpu else stored_device_identity(worker, device_key),
        'settings_sig': SIG, 'backend': 'CPU' if cpu else 'OPTIX', 'status': 'done', 'seconds': 2.08,
        'blender_version': '4.2.19', 'epoch': worker.benchmark_epoch,
    }
    if cpu:
        body['threads'] = 32
    body.update(fields)
    return body


def seed(worker, device_key=KEY, **fields):
    """Store a ``done`` row for ``device_key`` straight in the database (a passed benchmark)."""
    cpu = device_key == 'cpu'
    values = {
        'identity': CPU_NAME if cpu else stored_device_identity(worker, device_key), 'settings_sig': SIG,
        'backend': 'CPU' if cpu else 'OPTIX', 'status': BenchmarkStatus.DONE, 'seconds': 2.08,
        'blender_version': '4.2.19',
    }
    values.update(fields)
    return DeviceBenchmark.objects.update_or_create(worker=worker, device_key=device_key, defaults=values)[0]
