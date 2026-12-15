# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the manager's benchmark gate on a Blender claim and on a retry (BM-17, BM-18, RT-5).
"""

import pytest

from workers.models import Worker

from tests.unit.manager.card_report_helpers import KEY, card
from .benchmark_helpers import _open_benchmark_gate, prepare, seed  # noqa: F401
from .job_retry_helpers import blender_job, blender_worker, error_of, fail_on, state
from .unreal_pilot_helpers import claim

pytestmark = pytest.mark.django_db
NO_DEVICE = "This machine has no benchmarked device for this job yet."


@pytest.fixture
def fleet(make_worker_client):
    """A prepared accepted worker (one card and the CPU) and its client."""
    worker, client = blender_worker(make_worker_client, 'gate-a')
    prepare(worker)
    return worker, client


class TestClaim:
    def test_a_worker_with_no_current_row_is_refused(self, fleet, asset):
        """BM-18: no done row of a usable device, no claim."""
        worker, client = fleet
        job = blender_job(asset)

        resp = claim(client, job, worker)

        assert resp.status_code == 409 and resp.data['error'] == NO_DEVICE

    @pytest.mark.parametrize('render_device, key, allowed', [
        ('CPU', 'cpu', True), ('CPU', KEY, False), ('GPU', KEY, True), ('GPU', 'cpu', False),
        ('ANY', 'cpu', True), ('ANY', KEY, True),
    ])
    def test_a_row_of_a_device_the_job_can_use_is_enough(self, fleet, asset, render_device, key, allowed):
        """BM-18: GPU needs a card row, CPU the cpu row, ANY either."""
        worker, client = fleet
        seed(worker, key)

        resp = claim(client, blender_job(asset, render_device=render_device), worker)

        assert resp.status_code == (200 if allowed else 409)

    def test_a_failed_row_or_another_signature_does_not_count(self, fleet, asset):
        """BM-17: only a current done row clears a device."""
        worker, client = fleet
        seed(worker, KEY, status='failed', seconds=None, error='no GPU')
        seed(worker, 'cpu', settings_sig='b' * 64)

        assert claim(client, blender_job(asset), worker).status_code == 409

    def test_a_blank_stored_signature_makes_no_row_current(self, fleet, asset):
        """BM-17: fails closed until the worker reports its settings."""
        worker, client = fleet
        seed(worker)
        Worker.objects.filter(pk=worker.pk).update(benchmark_settings_sig='')

        assert claim(client, blender_job(asset), worker).status_code == 409

    @pytest.mark.parametrize('change', [
        {'cards': [card(ticked=False)]}, {'cards': [card(state='lost')]}, {'cards': [card(blender=False)]},
        {'cards': [card(device_id=0x1234)]}, {'method': 'gpu'},
    ], ids=['unticked', 'lost', 'no blender', 'other model', 'cpu not in use'])
    def test_a_row_of_a_device_no_longer_live_is_not_current(self, fleet, asset, change):
        """BM-17: the card and method of the stored report decide."""
        worker, client = fleet
        seed(worker, KEY)
        seed(worker, 'cpu')
        method = change.get('method', 'cpu_gpu')
        Worker.objects.filter(pk=worker.pk).update(card_status={'method': method, 'cards': change.get('cards', [card()])})

        job = blender_job(asset, render_device='GPU' if 'cards' in change else 'CPU')

        assert claim(client, job, worker).status_code == 409

    def test_the_version_and_approval_messages_come_first(self, fleet, asset):
        """BM-18: a missing version, then a pending worker, are told before the benchmark text."""
        worker, client = fleet
        job = blender_job(asset)
        Worker.objects.filter(pk=worker.pk).update(available_tools={'blender': []})
        assert 'Blender version' in claim(client, job, worker).data['error']

        Worker.objects.filter(pk=worker.pk).update(available_tools={'blender': ['4.2.19']}, approval='pending')
        assert claim(client, job, worker).data['error'] == "This worker is waiting for approval."


class TestRetry:
    def test_a_retry_needs_another_machine_with_a_passed_device(self, make_worker_client, asset):
        """RT-5: the only other online worker has no passed device, so the failure is ERROR at once."""
        a, a_client = blender_worker(make_worker_client, 'gate-fail')
        b, _b_client = blender_worker(make_worker_client, 'gate-idle')
        for worker in (a, b):
            prepare(worker)
        seed(a)
        job = blender_job(asset)

        fail_on(a, a_client, job, 'boom')

        assert state(job)[0] == 'ERROR'
        assert 'no other machine is available' in error_of(job)

    def test_a_retry_goes_to_a_machine_that_passed(self, make_worker_client, asset):
        """RT-5: a passed device on the other machine keeps the job QUEUED."""
        a, a_client = blender_worker(make_worker_client, 'gate-fail2')
        b, _b_client = blender_worker(make_worker_client, 'gate-ok')
        for worker in (a, b):
            prepare(worker)
            seed(worker)
        job = blender_job(asset)

        fail_on(a, a_client, job, 'boom')

        assert state(job) == ('QUEUED', None)


def test_an_apple_gpu_row_is_current_and_clears_the_gate(make_worker_client, asset):
    """BM-17, BM-18: the row's ``apple:<name>`` identity matches the stored card, so a GPU claim passes."""
    worker, client = blender_worker(make_worker_client, 'gate-apple')
    prepare(worker, cards=[card(key='apple-gpu', name='Apple M2 Max', vendor_id=None, device_id=None,
                                revision_id=None, backend='METAL')])
    seed(worker, 'apple-gpu', identity='apple:Apple M2 Max', backend='METAL')

    assert claim(client, blender_job(asset, render_device='GPU'), worker).status_code == 200
