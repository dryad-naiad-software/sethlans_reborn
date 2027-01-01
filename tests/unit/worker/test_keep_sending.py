# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A finished result is kept and sent again while the manager is away (#897)."""
import json

import pytest
import requests

from sethlans_worker_agent import (
    agent_loop, api_conflict, api_extras, api_handler, config, job_lifecycle, job_processor, job_report, keep_sending,
)
from tests.unit.worker.executors._fakes import blender_job, install_capacity, make_result

DOWN = requests.exceptions.ConnectionError('refused')
JOB = {'id': 4, 'name': 'Frame'}


class Clock:
    """Time passes only in the pauses."""

    def __init__(self):
        self.now = 1000.0
        self.during_pause = []  # called once each, in the first pause

    def __call__(self):
        return self.now

    def pass_by(self, seconds):
        self.now += seconds

    def sleep(self, seconds):
        self.pass_by(seconds)
        while self.during_pause:
            self.during_pause.pop()()


def answer(status, body=None, **headers):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    response.headers.update({name.replace('_', '-'): value for name, value in headers.items()})
    return response


class Manager:
    """Answers each kind of request with what the test sets; 200 otherwise."""

    def __init__(self, clock):
        self.clock, self.calls, self.says, self.reasons = clock, [], {}, []

    def request(self, method, url, json=None, **_kwargs):
        name = {'patch': 'report'}.get(method) or url.rstrip('/').rsplit('/', 1)[1]
        self.calls.append(name)
        if 'reason' in (json or {}):
            self.reasons.append(json['reason'])
        said = self.says.get(name, answer(200))
        said = said() if callable(said) else said
        if isinstance(said, Exception):
            raise said
        return said

    def away_for(self, seconds, *names, how=DOWN):
        back = self.clock.now + seconds
        for name in names:
            self.says[name] = lambda: how if self.clock.now < back else answer(200)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def manager(monkeypatch, clock):
    manager = Manager(clock)
    monkeypatch.setattr(config, 'MANAGER_API_URL', 'https://m/api/')
    monkeypatch.setattr(api_handler.time, 'sleep', clock.pass_by)  # between its three quick tries
    for module in (api_handler, api_extras):
        monkeypatch.setattr(module, 'get_session', lambda: manager)
    return manager


@pytest.fixture
def picture(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'WORKER_OUTPUT_DIR', str(tmp_path))
    path = tmp_path / '4' / 'frame_0001.png'
    path.parent.mkdir()
    path.write_bytes(b'png')
    return path


def _window(clock, stopped=lambda: False):
    return keep_sending.Window(4, stopped, clock=clock, sleep=clock.sleep)


def _report(clock, result, job=JOB, stopped=lambda: False):
    job_report.report_result(job, result, job_processor, _window(clock, stopped))


def _statuses():
    return [entry['status'] for entry in job_processor.get_recent_jobs_snapshot()]


@pytest.mark.parametrize('how', [DOWN, requests.exceptions.ReadTimeout(), answer(502), answer(429, Retry_After='9'),
                                 requests.exceptions.ChunkedEncodingError()],
                         ids=['refused', 'timeout', 'caddy-alone', 'asked-to-wait', 'broken-off'])
def test_a_result_outlives_a_restart_of_the_manager(clock, manager, picture, how):
    """#897: the worker gave up after three seconds; the picture was rendered again as a failed try."""
    manager.away_for(90, 'upload_output', 'report', how=how)

    _report(clock, make_result(output_path=str(picture)))

    assert manager.calls[-2:] == ['upload_output', 'report'] and manager.calls.count('report') == 1
    assert _statuses() == ['DONE']
    assert not picture.parent.exists()


def test_only_the_report_is_sent_again_when_the_picture_arrived(clock, manager, picture):
    """#897: the manager went away between the upload and the report."""
    manager.away_for(90, 'report')

    _report(clock, make_result(output_path=str(picture)))

    assert manager.calls.count('upload_output') == 1 and manager.calls.count('report') > 3
    assert _statuses() == ['DONE']


@pytest.mark.parametrize('gone', [answer(409, {'error': 'Job is no longer assigned to this worker.'}),
                                  answer(404, {'detail': f'{api_conflict.JOB_DELETED} the given query.'})],
                         ids=['canceled', 'deleted'])
def test_a_job_taken_away_during_the_wait_is_dropped(clock, manager, picture, gone):
    """#897: cancelled, queued again or deleted meanwhile: nothing more is sent and no file stays."""
    manager.says['upload_output'] = DOWN
    clock.during_pause.append(lambda: manager.says.update(upload_output=gone))

    _report(clock, make_result(output_path=str(picture)))

    assert 'report' not in manager.calls
    assert not picture.parent.exists()


@pytest.mark.parametrize('status', [400, 403, 404, 413])
def test_a_refusal_is_final(clock, manager, picture, status):
    """#897: the same request would be refused again; the file stays for a person, as before."""
    manager.says['upload_output'] = answer(status, {'detail': 'no'})

    _report(clock, make_result(output_path=str(picture)))

    assert manager.calls == ['upload_output', 'report']
    assert _statuses() == ['ERROR'] and picture.exists()


def test_the_wait_ends_and_the_report_is_then_sent_once(clock, manager, picture):
    """#897: one limit for the whole result, not one for each of its requests."""
    manager.says.update(upload_output=DOWN, report=DOWN)
    start = clock.now

    _report(clock, make_result(output_path=str(picture)))

    assert keep_sending.KEEP_SECONDS <= clock.now - start < keep_sending.KEEP_SECONDS + 10
    assert manager.calls.count('report') == api_handler.MAX_RETRIES
    assert picture.exists()


@pytest.mark.parametrize('result, job, sent, kept', [
    ({}, JOB, 'yield-requeue', False),
    ({}, {**JOB, 'renderer': 'UNREAL'}, 'release', True),  # its files are not in this folder
    ({'success': False, 'error_message': 'boom'}, JOB, None, False),  # a failed try counts: nothing is handed back
], ids=['blender', 'unreal', 'failed'])
def test_a_stop_during_the_wait_hands_a_finished_job_back(clock, manager, picture, result, job, sent, kept):
    """#897: the worker stops at once, and the render is no failed try."""
    stopped = []
    manager.says.update(upload_output=DOWN, report=DOWN)
    clock.during_pause.append(lambda: stopped.append(True))
    before = clock.now

    _report(clock, make_result(output_path=str(picture), **result), job=job, stopped=lambda: bool(stopped))

    assert [name for name in manager.calls if name not in ('upload_output', 'report')] == ([sent] if sent else [])
    assert clock.now - before < 5
    assert picture.parent.exists() is kept
    assert _statuses() == []


FULL = answer(507, {'code': 'disk_full'}, Retry_After='60')


def test_a_result_outlives_an_hour_of_a_full_disk(clock, manager, picture):
    """A person frees some space: the picture arrives, long after the ten minutes of #897."""
    manager.away_for(3000, 'upload_output', how=FULL)

    _report(clock, make_result(output_path=str(picture)))

    assert _statuses() == ['DONE'] and manager.calls[-2:] == ['upload_output', 'report']


def test_the_hand_back_after_a_full_disk_has_its_own_ten_minutes(clock, manager, picture):
    """#920: the manager goes away at the end of the hour. Left behind, the good render would be a failed try."""
    start = clock.now
    manager.says['upload_output'] = FULL
    back = start + keep_sending.KEEP_FULL_SECONDS + 300
    manager.says['yield-requeue'] = lambda: DOWN if clock.now < back else answer(200)
    _report(clock, make_result(output_path=str(picture)))
    assert back <= clock.now < back + 60 and manager.calls[-1] == 'yield-requeue'
    assert not picture.exists()


def test_a_disk_that_stays_full_hands_the_finished_job_back(clock, manager, picture):
    """A good render is no failed try; that the manager then only breaks off the sending does not change it."""
    answers = iter([FULL] * api_handler.MAX_RETRIES)
    manager.says['upload_output'] = lambda: next(answers, DOWN)
    start = clock.now

    _report(clock, make_result(output_path=str(picture)))

    assert set(manager.calls) == {'upload_output', 'yield-requeue'} and manager.reasons == ['manager_disk_full']
    assert keep_sending.KEEP_FULL_SECONDS <= clock.now - start < keep_sending.KEEP_FULL_SECONDS + 10
    assert _statuses() == [] and not picture.parent.exists()


def test_the_card_is_free_and_the_job_still_listed_during_the_wait(clock, manager, picture, mocker):
    """#897: the next job gets the card, and the heartbeat keeps the manager from taking this one back."""
    capacity = install_capacity()
    mocker.patch.object(job_processor, '_build_poll_params', return_value={})
    job = blender_job(4)
    mocker.patch.object(api_handler, 'poll_for_available_jobs', return_value=[job])
    assert job_processor.poll_and_claim_job(worker_id=1) is job
    mocker.patch('sethlans_worker_agent.blender_executor.execute_blender_job', return_value=(
        True, False, False, '', '', '', str(picture), None, None, None))
    window = _window(clock)
    mocker.patch.object(job_lifecycle.keep_sending, 'Window', return_value=window)
    seen = []
    clock.during_pause.append(lambda: seen.append((capacity.has_no_reservations(), job_processor.get_unfinished_job_ids())))
    manager.away_for(90, 'upload_output')

    job_lifecycle.process_claimed_job(job)

    assert seen == [(True, [4])]
    assert job_processor.get_unfinished_job_ids() == [] and _statuses() == ['DONE']


def test_a_stop_at_the_very_end_still_hands_the_job_back(clock):
    """#897: a stop during the last try was taken for the end of the time, and the render for a failed one."""
    start, stopped = clock.now, []

    def send():
        if clock.now - start >= keep_sending.KEEP_SECONDS:
            stopped.append(True)
        return keep_sending.TryAgain('away')

    with pytest.raises(keep_sending.SendingStopped):
        _window(clock, lambda: bool(stopped)).until_answered(send)


def test_the_pauses_grow_and_follow_the_manager(clock):
    """#897: no crowd of requests at a manager that has just started."""
    asked = iter([None, None, None, None, None, 7, None])
    calls = []

    def send():
        calls.append(clock.now)
        again = next(asked, 'done')
        return True if again == 'done' else keep_sending.TryAgain('away', again)

    assert _window(clock).until_answered(send) is True
    assert [later - earlier for earlier, later in zip(calls, calls[1:])] == [5, 10, 20, 30, 30, 7, 30]


@pytest.mark.parametrize('asked, pause', [('0', 1), ('20', 20), ('86400', 60), ('soon', None), ('-5', None)])
def test_retry_after_is_kept_within_limits(asked, pause):
    """#897: a Retry-After of a day must not end the sending."""
    assert keep_sending.after_answer(answer(503, Retry_After=asked)).asked == pause


def test_no_job_is_claimed_while_many_results_wait(clock, mocker):
    """#897: a manager that answers but takes no results would let the files pile up."""
    mocker.patch.object(agent_loop, '_benchmark_holds_claims', return_value=False)
    mocker.patch.object(job_processor, 'capacity_is_full', return_value=False)
    held = []

    def waiting(more):
        def look():
            held.append(agent_loop._claims_must_wait(None, False))
            if more:
                waiting(more - 1)
        clock.during_pause.append(look)
        answers = iter([keep_sending.TryAgain('HTTP 500'), True])
        assert _window(clock).until_answered(lambda: next(answers))
    waiting(keep_sending.MAX_WAITING - 1)

    assert held == [False] * (keep_sending.MAX_WAITING - 1) + [True]
    assert not keep_sending.claims_must_wait()
