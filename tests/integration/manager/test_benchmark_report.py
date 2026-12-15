# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the benchmark report, the heartbeat's settings signature and the answer (BM-9, BM-12 to BM-14, BM-19).
"""

from unittest import mock

import pytest
from django.db import IntegrityError, transaction

from workers.models import DeviceBenchmark, Worker
from workers.services import benchmarks

from tests.unit.manager.card_report_helpers import KEY, KEY_2, card
from .benchmark_helpers import HEARTBEAT, REPORT, SIG, _open_benchmark_gate, prepare, report, seed  # noqa: F401

pytestmark = pytest.mark.django_db
REGISTRATION = {'os': 'Linux', 'ip_address': '10.0.0.5', 'available_tools': {}}


@pytest.fixture
def worker_client(make_worker_client):
    worker, client, _token = make_worker_client('bench-host')
    prepare(worker)
    return worker, client


def _rows(worker):
    return {row.device_key: row for row in DeviceBenchmark.objects.filter(worker=worker)}


class TestReport:
    def test_a_valid_report_is_stored(self, worker_client):
        """BM-9, BM-12, BM-13: a card row and a cpu row are stored with every field."""
        worker, client = worker_client

        for key in (KEY, 'cpu'):
            resp = client.post(REPORT, report(worker, key), format='json')
            assert resp.status_code == 200 and resp.json() == {'stored': True}

        rows = _rows(worker)
        assert (rows[KEY].status, rows[KEY].seconds, rows[KEY].backend, rows[KEY].threads) == ('done', 2.08, 'OPTIX', None)
        assert (rows['cpu'].identity, rows['cpu'].backend, rows['cpu'].threads) == ('AMD Ryzen 9 7950X', 'CPU', 32)

    def test_a_new_identity_or_signature_replaces_the_row(self, worker_client):
        """BM-13: one row per device; a different signature replaces it."""
        worker, client = worker_client
        client.post(REPORT, report(worker), format='json')

        client.post(REPORT, report(worker, settings_sig='b' * 64, seconds=3.5), format='json')

        row = DeviceBenchmark.objects.get(worker=worker)
        assert (row.settings_sig, row.seconds) == ('b' * 64, 3.5)

    def test_a_failed_report_is_stored_without_seconds(self, worker_client):
        """BM-9, BM-12: failed has no seconds and keeps its error."""
        worker, client = worker_client

        resp = client.post(REPORT, report(worker, status='failed', seconds=None, error='GPU check failed'), format='json')

        assert resp.status_code == 200
        row = DeviceBenchmark.objects.get(worker=worker)
        assert (row.status, row.seconds, row.error) == ('failed', None, 'GPU check failed')

    @pytest.mark.parametrize('change', [
        {'device_key': 'pci:0000:99:00.0'},
        {'identity': '10de:2b85:ff'},
        {'backend': 'VULKAN'},
        {'backend': 'CPU'},
        {'settings_sig': 'A' * 64},
        {'settings_sig': 'abc'},
        {'seconds': 0.01},
        {'seconds': 3601},
        {'seconds': None},
        {'epoch': -1},
        {'status': 'maybe'},
        {'blender_version': '4.2'},
        {'threads': 8},
        {'settings_sig': 'a' * 65},
        {'settings_sig': 'a' * 64 + 'X'},
        {'blender_version': 'x4.2.19'},
        {'device_key': ' ' + KEY},
    ], ids=lambda change: next(iter(change)) + '=' + str(next(iter(change.values()))))
    def test_an_invalid_report_is_refused_and_stores_nothing(self, worker_client, change):
        """BM-13, AC-9: the device, identity, backend, signature and ranges are checked."""
        worker, client = worker_client

        resp = client.post(REPORT, report(worker, **change), format='json')

        assert resp.status_code == 400
        assert not DeviceBenchmark.objects.exists()

    def test_a_cpu_report_needs_threads(self, worker_client):
        """BM-9: a cpu report carries its thread count."""
        worker, client = worker_client
        body = report(worker, 'cpu')
        del body['threads']

        resp = client.post(REPORT, body, format='json')

        assert resp.status_code == 400
        assert not DeviceBenchmark.objects.exists()

    def test_a_cpu_report_with_a_card_backend_is_refused(self, worker_client):
        """BM-13: the cpu device is benchmarked on the CPU."""
        worker, client = worker_client

        resp = client.post(REPORT, report(worker, 'cpu', backend='OPTIX'), format='json')

        assert resp.status_code == 400

    def test_a_stale_epoch_is_409_and_stores_nothing(self, worker_client):
        """BM-13, BM-15: a run that started before a Run again is refused."""
        worker, client = worker_client
        Worker.objects.filter(pk=worker.pk).update(benchmark_epoch=3)

        resp = client.post(REPORT, report(worker, epoch=2), format='json')

        assert resp.status_code == 409 and resp.json() == {'error': 'stale_epoch'}
        assert not DeviceBenchmark.objects.exists()

    def test_only_a_worker_token_may_report(self, worker_client, admin_client):
        """BM-9: an admin session is refused."""
        worker, _client = worker_client

        assert admin_client.post(REPORT, report(worker), format='json').status_code == 403

    def test_a_worker_cannot_report_another_workers_device(self, worker_client, make_worker_client):
        """BM-13: the caller's own stored cards decide; another worker's key is not one of them."""
        worker, _client = worker_client
        other, other_client, _token = make_worker_client('other-host')
        prepare(other, cards=[card(key=KEY_2)])

        resp = other_client.post(REPORT, report(worker, KEY), format='json')

        assert resp.status_code == 400

    def test_a_form_body_is_refused(self, worker_client):
        """BM-9: strict JSON."""
        _worker, client = worker_client

        assert client.post(REPORT, {'device_key': 'cpu'}, format='multipart').status_code == 415

    def test_the_status_and_check_constraint_agree(self, worker_client):
        """BM-12: a done row needs seconds and a failed row has none, in the database too."""
        worker, _client = worker_client

        with pytest.raises(IntegrityError), transaction.atomic():
            seed(worker, seconds=None)


class TestAppleIdentity:
    @pytest.fixture
    def apple(self, make_worker_client):
        worker, client, _token = make_worker_client('apple-host')
        prepare(worker, cards=[card(key='apple-gpu', name='Apple M2 Max', vendor_id=None, device_id=None,
                                    revision_id=None, backend='METAL')])
        return worker, client

    def _body(self, worker, identity):
        return report(worker, 'apple-gpu', identity=identity, backend='METAL')

    def test_the_apple_gpu_is_identified_by_its_stored_name(self, apple):
        """BM-13: ``apple:<name>`` of the stored card is accepted; another name is refused."""
        worker, client = apple

        assert client.post(REPORT, self._body(worker, 'apple:Apple M3'), format='json').status_code == 400
        assert client.post(REPORT, self._body(worker, 'apple:Apple M2 Max'), format='json').status_code == 200

    def test_an_apple_gpu_named_by_its_key_refuses_reports(self, apple):
        """BM-13: a stored name equal to the key is no identity."""
        worker, client = apple
        prepare(worker, cards=[card(key='apple-gpu', name='apple-gpu', backend='METAL')])

        resp = client.post(REPORT, self._body(worker, 'apple:apple-gpu'), format='json')

        assert resp.status_code == 400 and not DeviceBenchmark.objects.exists()
        assert 'no benchmark identity' in resp.json()['error']


class TestSettingsSignature:
    @pytest.mark.parametrize('extra', [{}, REGISTRATION], ids=['periodic', 'registration'])
    def test_a_valid_signature_is_stored(self, worker_client, extra):
        """BM-19: both handlers store it."""
        worker, client = worker_client

        body = {'hostname': worker.hostname, 'benchmark_settings_sig': 'c' * 64, **extra}
        resp = client.post(HEARTBEAT, body, format='json')

        assert resp.status_code == 200
        assert Worker.objects.get(pk=worker.pk).benchmark_settings_sig == 'c' * 64

    @pytest.mark.parametrize('sig', [None, 'ABC', 12, 'g' * 64], ids=['missing', 'short', 'number', 'not hex'])
    def test_a_missing_or_bad_signature_is_blank_and_never_a_400(self, worker_client, sig):
        """BM-19: stored blank with a WARNING; the heartbeat still answers 200 and updates last_seen."""
        worker, client = worker_client
        before = Worker.objects.get(pk=worker.pk).last_seen
        body = {'hostname': worker.hostname} | ({} if sig is None else {'benchmark_settings_sig': sig})

        with mock.patch('workers.views.heartbeat_validators.logger') as log:
            resp = client.post(HEARTBEAT, body, format='json')

        assert resp.status_code == 200
        stored = Worker.objects.get(pk=worker.pk)
        assert stored.benchmark_settings_sig == '' and stored.last_seen > before
        assert log.warning.call_count == 1

    def test_a_registration_without_it_keeps_the_stored_value(self, worker_client):
        """BM-19: optional on registration (no profile yet), and nothing is logged."""
        worker, client = worker_client

        with mock.patch('workers.views.heartbeat_validators.logger') as log:
            resp = client.post(HEARTBEAT, {'hostname': worker.hostname, **REGISTRATION}, format='json')

        assert resp.status_code == 200
        assert Worker.objects.get(pk=worker.pk).benchmark_settings_sig == SIG
        assert 'benchmark' not in str(log.warning.call_args_list)


class TestAnswer:
    def test_an_accepted_workers_answer_lists_its_rows_and_epoch(self, worker_client):
        """BM-14: ``benchmarks`` (the four matching fields) and ``benchmark_epoch``."""
        worker, client = worker_client
        seed(worker)
        Worker.objects.filter(pk=worker.pk).update(benchmark_epoch=4)

        body = client.post(HEARTBEAT, {'hostname': worker.hostname, 'benchmark_settings_sig': SIG}, format='json').json()

        assert body['benchmarks'] == [{
            'device_key': KEY, 'identity': '10de:2b85:00a1', 'settings_sig': SIG, 'status': 'done'}]
        assert body['benchmark_epoch'] == 4
        assert 'required_blender_versions' in body and 'benchmark_display' not in body

    def test_a_pending_workers_answer_has_none_of_the_three(self, worker_client):
        """BM-14, BM-4: a pending worker gets no rows, no epoch and no required versions."""
        worker, client = worker_client
        Worker.objects.filter(pk=worker.pk).update(approval='pending')

        body = client.post(HEARTBEAT, {'hostname': worker.hostname}, format='json').json()

        assert not {'benchmarks', 'benchmark_epoch', 'required_blender_versions'} & set(body)

    def test_the_rows_are_read_before_the_epoch(self, worker_client):
        """BM-14: a Run again committed between the reads gives the old rows with the new epoch."""
        worker, _client = worker_client
        seed(worker)
        real = Worker.objects.filter

        def run_again_then_filter(*args, **kwargs):  # the epoch's query is the first Worker filter
            DeviceBenchmark.objects.filter(worker=worker).delete()
            Worker.objects.all().filter(pk=worker.pk).update(benchmark_epoch=9)
            return real(*args, **kwargs)

        with mock.patch.object(benchmarks.Worker.objects, 'filter', side_effect=run_again_then_filter):
            answer = benchmarks.answer_fields(worker)

        assert [row['device_key'] for row in answer['benchmarks']] == [KEY]
        assert answer['benchmark_epoch'] == 9
