# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-3, BM-9, BM-14, BM-19: the benchmark in the heartbeat, its report call, and the worker page's view."""
import pytest
import requests

from sethlans_worker_agent import api_benchmark, heartbeat_hooks, job_processor
from sethlans_worker_agent.benchmark import due
from sethlans_worker_agent.benchmark import heartbeat as benchmark_heartbeat
from sethlans_worker_agent.capacity import WorkerCapacity
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER
from sethlans_worker_agent.cards import holds_view
from sethlans_worker_agent.web_ui import status
from tests.unit.worker.benchmark._bench import live, row_of
from tests.unit.worker.executors._fakes import key


@pytest.fixture
def capacity(monkeypatch):
    profile, devices = live(monkeypatch)
    cap = WorkerCapacity(profile)
    job_processor._capacity = cap
    cap.devices = devices
    return cap


def test_the_settings_signature_is_sent_on_later_heartbeats_only(capacity):
    """BM-19: ``benchmark_settings_sig`` is added after the registration heartbeat, never on it."""
    registration, later = {}, {}
    benchmark_heartbeat.add_to(registration, registration=True)
    benchmark_heartbeat.add_to(later)
    assert registration == {} and later == {'benchmark_settings_sig': due.settings_signature(capacity.profile)}


def test_no_signature_before_the_profile_exists():
    """BM-19: without a capacity the heartbeat simply goes without the field."""
    payload = {}
    benchmark_heartbeat.add_to(payload)
    assert payload == {}


def test_an_answer_stores_rows_and_epoch_and_clears_the_devices_they_match(capacity):
    """BM-3, BM-10, BM-14: the rows of the answer are matched against the live devices; the gate follows."""
    devices = capacity.devices
    benchmark_heartbeat.handle_answer({'benchmarks': [row_of(devices[0]), row_of(devices[1], 'failed')],
                                       'benchmark_epoch': 4})
    assert due.epoch() == 4
    assert capacity.free_device_prefs() == ['GPU', 'ANY'] and capacity.reserve_for_job(1, 'GPU').card_keys == (key(0),)


def test_a_pending_workers_answer_has_no_rows_and_clears_nothing(capacity):
    """BM-14: no ``benchmarks`` and no epoch (a worker waiting for approval): nothing is cleared, nothing runs."""
    benchmark_heartbeat.handle_answer({'id': 3})
    assert due.epoch() is None and capacity.free_device_prefs() == []


def test_malformed_rows_and_epochs_are_ignored_without_raising(capacity):
    """BM-14: an answer is data; bad rows, a bool or a negative epoch are dropped."""
    benchmark_heartbeat.handle_answer({'benchmarks': [{'device_key': 1}, 'x', row_of(capacity.devices[0])],
                                       'benchmark_epoch': True})
    assert due.epoch() is None and len(due._rows) == 1
    benchmark_heartbeat.handle_answer(None)


def test_the_hooks_call_the_identity_the_benchmark_and_the_log_request(mocker):
    """BM-3, #895: ``system_monitor`` has one call per site; the hooks make all three."""
    identity = mocker.patch.object(heartbeat_hooks, 'identity_heartbeat')
    bench = mocker.patch.object(heartbeat_hooks, 'benchmark_heartbeat')
    log = mocker.patch.object(heartbeat_hooks, 'log_request')
    heartbeat_hooks.add_to({'a': 1}, registration=True)
    heartbeat_hooks.handle_answer({'b': 2})
    identity.add_to.assert_called_once_with({'a': 1}, registration=True)
    bench.add_to.assert_called_once_with({'a': 1}, True)
    identity.handle_answer.assert_called_once_with({'b': 2})
    bench.handle_answer.assert_called_once_with({'b': 2})
    log.add_to.assert_called_once_with({'a': 1})
    log.handle_answer.assert_called_once_with({'b': 2})


class _Response:
    def __init__(self, status_code, body=None):
        self.status_code, self._body = status_code, body or {}
        self.text = str(self._body)

    def json(self):
        return self._body


@pytest.mark.parametrize('status_code, body, outcome', [
    (200, {'stored': True}, 'reported'),
    (409, {'error': 'stale_epoch'}, 'stale'),
    (409, {'error': 'other'}, 'rejected'),
    (400, {'error': 'identity'}, 'rejected'),
    (401, {}, 'unsent'),
    (500, {}, 'unsent')])
def test_the_report_answer_decides_the_outcome(mocker, status_code, body, outcome):
    """BM-9: 200 reported; 409 stale_epoch dropped (not parked); another 4xx parks; 5xx is retried, then unsent."""
    session = mocker.Mock()
    session.request.return_value = _Response(status_code, body)
    mocker.patch.object(api_benchmark, 'get_session', return_value=session)
    mocker.patch.object(api_benchmark, 'get_auth_headers', return_value={})
    mocker.patch.object(api_benchmark, 'handle_auth_response')
    sleeps = []
    assert api_benchmark.post_report({'x': 1}, sleep=sleeps.append).outcome == outcome
    retried = status_code == 500
    assert session.request.call_count == (3 if retried else 1) and len(sleeps) == (2 if retried else 0)
    method, url = session.request.call_args.args[:2]
    assert method == 'post' and url.endswith('heartbeat/benchmark/')


def test_a_network_error_is_unsent_after_the_retries(mocker):
    """BM-9: no answer: standard retries, then the device waits (``unsent``)."""
    session = mocker.Mock()
    session.request.side_effect = requests.exceptions.ConnectionError('down')
    mocker.patch.object(api_benchmark, 'get_session', return_value=session)
    mocker.patch.object(api_benchmark, 'get_auth_headers', return_value={})
    assert api_benchmark.post_report({}, sleep=lambda seconds: None).outcome == 'unsent'
    assert session.request.call_count == 3


def test_the_worker_page_shows_the_benchmark_hold_and_the_parked_devices():
    """BM-3a, BM-6: owner -1 is "benchmark" (not job 0); parked devices are listed with their reason."""
    assert status._gpu_allocation_labels({key(0): BENCH_OWNER, key(1): -8, key(2): 5}) == {
        key(0): 'benchmark', key(1): '7 (held until restart)', key(2): 5}
    due.set_parked([{'device_key': 'cpu', 'reason': 'why'}])
    assert due.parked_snapshot() == [{'device_key': 'cpu', 'reason': 'why'}]


def test_a_card_held_by_the_benchmark_shows_no_job():
    """BM-6: the card report names no job for the benchmark's hold."""
    holds = holds_view.Holds({key(0): (BENCH_OWNER, 'BLENDER'), key(1): (-8, 'BLENDER')})
    assert holds.fields(key(0)) == {'job_id': None, 'renderer': None}
    assert holds.fields(key(1)) == {'job_id': 7, 'renderer': 'BLENDER'}


def test_the_report_retries_stop_waiting_at_a_shutdown(mocker):
    """BM-9: with the shutdown event the back-off is its wait, and no retry follows once it is set."""
    import threading
    session = mocker.Mock()
    session.request.return_value = _Response(500)
    mocker.patch.object(api_benchmark, 'get_session', return_value=session)
    mocker.patch.object(api_benchmark, 'get_auth_headers', return_value={})
    stop = threading.Event()
    stop.set()
    assert api_benchmark.post_report({}, stop).outcome == 'unsent'
    assert session.request.call_count == 1


def test_more_rows_than_the_cap_are_cut_without_a_false_warning(capacity, caplog):
    """BM-14: only malformed entries warn; valid rows past the cap are simply not read."""
    rows = [dict(row_of(capacity.devices[0]), device_key=f'k{i}') for i in range(benchmark_heartbeat.MAX_ROWS + 5)]
    assert len(benchmark_heartbeat._rows_of(rows)) == benchmark_heartbeat.MAX_ROWS
    assert 'malformed' not in caplog.text
