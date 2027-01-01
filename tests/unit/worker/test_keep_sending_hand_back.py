# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render that gave way to a person is given back once the manager is there again (#920).

Given back it is no failed try. Left behind, the manager's reconciliation counts it as one.
"""
from types import SimpleNamespace

import pytest
import requests

from sethlans_worker_agent import (
    api_handler, claim_generation, config, idle_detection, job_processor, job_report, keep_sending,
)
from shared.claim_header import CLAIM_GENERATION_HEADER
from tests.unit.worker.executors._fakes import make_result
from tests.unit.worker.test_keep_sending import DOWN, Clock, Manager, answer


class Farm(Manager):
    """A manager that also notes the claim each hand-back names and whether the machine was held back before it."""

    def __init__(self, clock):
        super().__init__(clock)
        self.claims, self.held, self.stopped = set(), [], []

    def request(self, method, url, **kwargs):
        self.claims.add(kwargs['headers'].get(CLAIM_GENERATION_HEADER))
        assert kwargs['timeout'] == (3, 5)  # #690: three tries stay under the 30 s a stopping worker gets
        assert self.held, 'the machine must be held back before the first call'
        return super().request(method, url, **kwargs)

    def give_back(self):
        """Report a render that was ended for a person."""
        result = make_result(success=False, was_yielded=True, grace_outcome='aborted', yield_monitor=SimpleNamespace(
            get_reason=lambda: SimpleNamespace(reason='artist_return_app_launch', progress=0.5)))
        window = keep_sending.Window(4, lambda: bool(self.stopped), clock=self.clock, sleep=self.clock.sleep)
        job_report.report_result({'id': 4, 'name': 'Frame'}, result, job_processor, window)


@pytest.fixture
def farm(monkeypatch, tmp_path):
    farm = Farm(Clock())
    monkeypatch.setattr(config, 'MANAGER_API_URL', 'https://m/api/')
    monkeypatch.setattr(config, 'WORKER_OUTPUT_DIR', str(tmp_path))
    monkeypatch.setattr(api_handler.time, 'sleep', farm.clock.pass_by)
    monkeypatch.setattr(api_handler, 'get_session', lambda: farm)
    monkeypatch.setattr(idle_detection, 'set_yield_cooldown', lambda: farm.held.append(True))
    monkeypatch.setitem(claim_generation._claims, 4, 7)
    (tmp_path / '4').mkdir()
    farm.folder = tmp_path / '4'
    return farm


@pytest.mark.parametrize('how', [DOWN, requests.exceptions.ReadTimeout(), answer(502)],
                         ids=['refused', 'timeout', 'caddy-alone'])
def test_it_outlives_a_restart_of_the_manager(farm, how):
    """#920: the worker gave up after three seconds, and the render became a failed try."""
    start = farm.clock.now
    farm.away_for(90, 'yield-requeue', how=how)

    farm.give_back()

    assert 90 <= farm.clock.now - start < 130  # taken at the first call after the return, then no more
    assert set(farm.calls) == {'yield-requeue'} and farm.claims == {'7'}
    assert not farm.folder.exists()


@pytest.mark.parametrize('status', [409, 403])
def test_any_other_answer_ends_it(farm, status):
    """#920: a 409: the earlier call had arrived, or the job is no longer ours. It is not asked again."""
    farm.says['yield-requeue'] = DOWN
    farm.clock.during_pause.append(lambda: farm.says.update({'yield-requeue': answer(status)}))

    farm.give_back()

    assert len(farm.calls) == api_handler.MAX_RETRIES + 1


def test_it_ends_after_the_same_time_as_a_result(farm):
    """#920: the job is then left to the manager."""
    start = farm.clock.now
    farm.says['yield-requeue'] = DOWN

    farm.give_back()

    assert keep_sending.KEEP_SECONDS <= farm.clock.now - start < keep_sending.KEEP_SECONDS + 10


@pytest.mark.parametrize('when, rounds', [('before', 1), ('in-the-pause', 2)])
def test_a_stop_of_the_worker_ends_the_wait(farm, when, rounds):
    """#920, #690: one last round when the stop came in a pause; none after a round that was made during the stop."""
    start = farm.clock.now
    farm.says['yield-requeue'] = DOWN
    if when == 'before':
        farm.stopped.append(True)
    else:
        farm.clock.during_pause.append(lambda: farm.stopped.append(True))

    farm.give_back()

    assert len(farm.calls) == rounds * api_handler.MAX_RETRIES
    assert farm.clock.now - start < 7  # the quick tries only


@pytest.mark.parametrize('full_before', [False, True], ids=['alone', 'after-a-full-disk'])
def test_a_hand_back_never_waits_for_the_disk(full_before):
    """It stores nothing: a 507, its own or the one of the result before, gives it no hour and is no error."""
    clock, full = Clock(), keep_sending.TryAgain('its disk is full', 60, full=True)
    window = keep_sending.Window(4, lambda: False, clock=clock, sleep=clock.sleep)
    if full_before:
        with pytest.raises(keep_sending.ManagerFull):
            window.until_answered(lambda: full)
    start = clock.now
    assert window.hand_back(lambda: full) is full
    assert clock.now - start == pytest.approx(keep_sending.KEEP_SECONDS, abs=1)
