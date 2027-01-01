# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The results of Unreal jobs are kept and sent again while the manager is away (#897)."""
import io

import pytest
import requests

from sethlans_worker_agent import api_extras, api_sequence, keep_sending
from sethlans_worker_agent.api_extras import PilotReport
from sethlans_worker_agent.blender_job_stop import WORKER_HARDWARE_CHANGED
from sethlans_worker_agent.keep_sending import TryAgain
from sethlans_worker_agent.unreal_executor.delivery import Delivery, DeliveryDeps, Outcome
from sethlans_worker_agent.unreal_executor.job_flow import FlowResult
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.sequence import test_audio_delivery as audio
from tests.unit.worker.unreal.sequence import test_piece_delivery as piece
from tests.unit.worker.unreal.sequence._pieces import audio_params, piece_params
from tests.unit.worker.unreal.test_delivery_card_key import KEY, _flow as pilot_flow

AWAY, DONE = PilotReport('failed', 502, '', TryAgain('HTTP 502')), PilotReport('done', 200)


def _picture(tmp_path):
    path = tmp_path / 'u.png'
    path.write_bytes(b'png')
    return FlowResult(prep=None, render_s=1.0, prep_s=1.0, warmup_s=0.0, warmup_ran=False, render_time_seconds=1,
                      outputs=[path])


class Calls(list):
    full = None  # what the manager answers while its disk is full
    releases = ()  # its answers to the releases, True after the last


KINDS = {
    'piece': (piece_params(start=100, end=101, lead=0), piece._flow_of, ['frame', 'frame', 'piece']),
    'sound': (audio_params(), audio._flow, ['sound']),
    'pilot': (params(kind='pilot'), lambda _tmp: pilot_flow(KEY), ['pilot']),
    'picture': (params(), _picture, ['upload']),
}


@pytest.fixture(params=KINDS)
def job(request, tmp_path, monkeypatch):
    """``deliver(cause)`` with a manager that is away at the first try of every request; ``calls`` in order."""
    monkeypatch.setattr(keep_sending, 'PAUSES_SECONDS', (0,))
    job_params, flow_of, sent = KINDS[request.param]
    calls, tried = Calls(), set()

    def call(name, good=DONE, away=AWAY):
        def answer(*args, **_kwargs):
            key = (name, args[1] if name == 'frame' else None)
            calls.append(name)
            if calls.full is not None:
                return calls.full if name == 'upload' else PilotReport('failed', 507, '', calls.full)
            if key in tried:
                return good
            tried.add(key)
            return away
        return answer

    def release(_job_id, reason):
        calls.append(('release', reason))
        return calls.releases.pop(0) if calls.releases else True

    deps = DeliveryDeps(
        release_job=release, mark_unreachable=None,
        upload=call('upload', True, TryAgain('ConnectionError')), report_pilot=call('pilot'), report_shots=None,
        upload_frame=call('frame'), report_piece=call('piece'), upload_sound=call('sound'))

    def deliver(cause=lambda: ''):
        delivery = Delivery(job_params, deps, Summary(), None, cause=cause)
        return delivery.deliver(Outcome('success', flow=flow_of(tmp_path)), True)
    return deliver, calls, sent


@pytest.mark.parametrize('cause', ['', WORKER_HARDWARE_CHANGED], ids=['quiet', 'card-lost'])
def test_every_request_is_sent_again(job, cause):
    """#897: pieces, sound, memory tests and single pictures; a lost card stops nothing, the files are on disk."""
    deliver, calls, sent = job
    result = deliver(lambda: cause)
    assert result.success
    assert calls == [name for name in sent for _twice in range(2)]


@pytest.mark.parametrize('cause, released', [('shutdown', [('release', 'shutdown')]), ('reassigned', [])])
def test_a_stop_during_the_wait_is_delivered_as_such(job, cause, released):
    """#897: a shutdown hands the job back uncounted; a job taken away is dropped."""
    deliver, calls, sent = job
    result = deliver(lambda: cause if calls else '')
    assert calls == sent[:1] + released
    assert result.released and not result.error_message


def test_a_disk_that_stays_full_releases_the_job_uncounted(job, monkeypatch):
    """The render was good: no error and no failed try, whichever request found no room."""
    deliver, calls, sent = job
    monkeypatch.setattr(keep_sending, 'KEEP_FULL_SECONDS', 0)
    calls.full = TryAgain('its disk is full', 60, full=True)
    result = deliver()
    assert calls == [sent[0], ('release', 'manager_disk_full')]
    assert result.released and not result.error_message


def test_the_release_after_a_full_disk_is_sent_again(job, monkeypatch):
    """#920: one lost request would make the good render a failed try."""
    deliver, calls, sent = job
    monkeypatch.setattr(keep_sending, 'KEEP_FULL_SECONDS', 0)
    calls.full, calls.releases = TryAgain('its disk is full', 60, full=True), [TryAgain('ConnectionError'), True]
    deliver()
    assert calls == [sent[0]] + [('release', 'manager_disk_full')] * 2


class _Session:
    def __init__(self, outcome):
        self.outcome = outcome

    def request(self, *_args, **_kwargs):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        response = requests.Response()
        response.status_code, response._content = self.outcome, b'{}'
        return response


@pytest.mark.parametrize('outcome, again', [
    (requests.exceptions.ConnectionError(), True), (503, True), (429, True),
    (401, False), (400, False), (409, False),
])
def test_the_calls_say_what_may_be_sent_again(monkeypatch, outcome, again):
    """#897: every result call of an Unreal job, after its own quick tries."""
    monkeypatch.setattr(api_extras, 'get_session', lambda: _Session(outcome))
    monkeypatch.setattr(api_extras, 'handle_auth_response', lambda response: response.status_code == 401)
    wav = audio.wav_bytes([0.1] * 10)

    class Wav(io.BytesIO):
        def fileno(self):
            return 0
    monkeypatch.setattr(api_sequence.os, 'fstat', lambda _fd: type('S', (), {'st_size': len(wav)}))
    quick = {'sleep': lambda seconds: None}
    reports = [
        api_extras.report_pilot_result(5, {}, **quick),
        api_sequence.upload_frame(5, 1, io.BytesIO(b'png'), 'a.png', **quick),
        api_sequence.upload_sound(5, Wav(wav), audio.OFFSET, False, 1.0, '', **quick),
    ]
    assert [isinstance(report.try_again, TryAgain) for report in reports] == [again] * 3


def test_a_sound_whose_answer_did_not_come_in_time_is_not_sent_twice(monkeypatch):
    """#897: the manager may still be storing its several GB."""
    monkeypatch.setattr(api_extras, 'get_session', lambda: _Session(requests.exceptions.ReadTimeout()))
    report, retry = api_sequence._send(5, api_sequence._Multipart([], io.BytesIO(b'x'), 1))
    assert (report.outcome, report.try_again, retry) == ('failed', None, False)


def _release(monkeypatch, outcome, answers, cause=lambda calls: ''):
    """The releases sent for a job that ends with ``outcome`` at a manager that gives ``answers``."""
    monkeypatch.setattr(keep_sending, 'PAUSES_SECONDS', (0,))
    calls, answers = [], iter(answers)
    deps = DeliveryDeps(
        release_job=lambda job_id, reason: (calls.append(reason), next(answers))[1], mark_unreachable=None, upload=None,
        report_pilot=None, report_shots=None, upload_frame=None, report_piece=None, upload_sound=None)
    result = Delivery(params(), deps, Summary(), None, cause=lambda: cause(calls)).deliver(outcome, True)
    assert result.released and not result.error_message
    return calls


AGAIN = TryAgain('ConnectionError')


def test_a_job_ended_for_low_memory_is_given_back_when_the_manager_returns(monkeypatch):
    """#920: left behind, it would count as a failed try; given back it does not (#803)."""
    low = Outcome('release', 'low', 'main_memory_low')
    assert _release(monkeypatch, low, [AGAIN, AGAIN, True]) == ['main_memory_low'] * 3


@pytest.mark.parametrize('stop_after, sent', [(0, 1), (1, 2)], ids=['stopping-already', 'during-the-wait'])
def test_a_stop_allows_no_more_waiting(monkeypatch, stop_after, sent):
    """#920, #690: one last call when the stop came in a pause, none when the call that failed was made during the stop."""
    looks = []

    def cause(calls):
        looks.append(len(calls))
        return 'shutdown' if len(looks) > stop_after else ''
    low = Outcome('release', 'low', 'main_memory_low')
    assert len(_release(monkeypatch, low, [AGAIN, AGAIN, AGAIN], cause)) == sent


@pytest.mark.parametrize('outcome', [Outcome('cancel', reason='shutdown'), Outcome('release', 'x', 'local_conflict')],
                         ids=['stop', 'counted-anyway'])
def test_other_releases_are_sent_once(monkeypatch, outcome):
    """#920, #690, and a release that counts as a failed try gains nothing by holding the card."""
    assert len(_release(monkeypatch, outcome, [AGAIN])) == 1
