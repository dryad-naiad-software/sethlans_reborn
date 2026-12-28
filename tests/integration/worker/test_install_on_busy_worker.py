# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#777: a worker whose jobs overlap makes room once for the install of a required Blender version.

Passes of ``agent_loop._run_loop_iteration`` with the real version sync, install back-off and waits, drain, polling
gate, capacity and card-check timing, and Unreal jobs on two cards. Faked: the manager's answers about a build,
the install itself, the card check's work, the job poll (``_Worker.claim``) and the clock. No network, no sleep.
"""
import threading
import time

import pytest

from sethlans_worker_agent import (
    agent, agent_loop, blender_from_manager, blender_install, blender_wait, job_processor, poll_wake, system_monitor,
    version_drain, version_sync,
)
from sethlans_worker_agent.blender_from_manager import ManagerAnswer, ManagerResult
from sethlans_worker_agent.capacity import card_check
from sethlans_worker_agent.tool_manager import tool_manager_instance
from tests.unit.worker.executors._fakes import install_capacity, key, reset_executor_state

VERSION, OTHER = '4.5.8', '5.0.1'
Outcome = blender_install.InstallOutcome


class _Worker:
    """Two cards; every pass claims a job when it may (the queue is never empty)."""

    def __init__(self, cards=2):
        self.capacity = install_capacity(gpu_slot_count=cards)
        self.capacity.assert_gpu_list_unchanged = lambda: self.events.append('card check')
        self.required = [VERSION]
        self.disk = []
        self.outcome = Outcome.INSTALLED
        self.manager = 'ready'
        self.now = 1000.0
        self.asks = self.heartbeats = self.last_job = 0
        self.events = []

    def heartbeat(self, is_busy, active_jobs, hold):
        self.heartbeats += 1
        answer = {'required_blender_versions': [{'series': v[:3], 'version': v} for v in self.required]}
        system_monitor._versions_ready = version_sync.sync_versions(answer, is_busy, active_jobs)

    def install(self, version, **_kwargs):
        assert not job_processor.get_active_jobs_snapshot()
        self.events.append('install')
        if self.outcome is Outcome.INSTALLED:
            self.disk.append(version)
        return blender_install.InstallResult(self.outcome)

    def ask(self, *_args, **_kwargs):
        self.asks += 1
        if self.manager == 'ready':
            return ('file', 'sha', 1), None
        return None, ManagerResult(ManagerAnswer.WAIT, state=self.manager)

    def claim(self, _worker_id):
        free = self.capacity.free_keys([key(0), key(1)][:self.capacity.total])
        if free:
            self.last_job += 1
            self.capacity.reserve_unreal_card(self.last_job, free[0])
            job_processor._active_jobs[self.last_job] = {}
            self.events.append(f'claim {self.last_job}')

    def end(self, job_id):
        del job_processor._active_jobs[job_id]
        self.capacity.release_slot(job_id)

    def run(self, passes=1):
        """The events of the next passes, 5 s apart."""
        self.events.clear()
        for _ in range(passes):
            agent_loop._run_loop_iteration(worker_id=1)
            self.now += 5
        return list(self.events)


@pytest.fixture
def start(mocker, monkeypatch):
    """``start(cards)``: a worker that failed to install a version at its start and now renders on every card."""
    reset_executor_state()

    def _start(cards=2, disk=()):
        worker = _Worker(cards)
        worker.disk.extend(disk)
        monkeypatch.setattr(blender_wait, '_clock', lambda: worker.now)
        monkeypatch.setattr(version_drain, '_clock', lambda: worker.now)
        monkeypatch.setattr(system_monitor, 'send_heartbeat', worker.heartbeat)
        monkeypatch.setattr(tool_manager_instance, 'scan_for_local_blenders',
                            lambda: [{'version': v} for v in worker.disk])
        monkeypatch.setattr(blender_install, 'install', worker.install)
        monkeypatch.setattr(blender_from_manager, 'get_auth_headers', lambda: {'Authorization': 'Token t'})
        monkeypatch.setattr(blender_from_manager, '_pinned_session', lambda _url: None)
        monkeypatch.setattr(blender_from_manager, '_metadata', worker.ask)
        monkeypatch.setattr(job_processor, 'get_and_claim_job', worker.claim)
        # As with Unreal ready; the heartbeat below runs in every pass and no periodic card check is due.
        monkeypatch.setattr(job_processor, 'asks_for_unreal', lambda: True)
        monkeypatch.setattr(job_processor, 'capacity_is_full',
                            lambda: not worker.capacity.free_keys(worker.capacity.profile.card_keys))
        monkeypatch.setattr(job_processor, '_last_drift_check_ts', time.monotonic())
        monkeypatch.setattr(card_check, 'check_during_unreal', lambda *_args: None)
        monkeypatch.setattr(poll_wake, 'last_wait_timed_out', lambda: True)
        mocker.patch.object(poll_wake, 'wait')
        for _ in range(cards):
            worker.claim(1)
        worker.run()
        return worker

    yield _start
    reset_executor_state()


@pytest.mark.parametrize('disk', [[], [OTHER]], ids=['no-blender', 'another-version-ready'])
def test_a_due_install_gets_its_moment_although_the_jobs_overlap(start, disk):
    """#777: the card that gets free takes no new job while the other renders; then the version is installed, the
    cards are looked at before an Unreal job takes one again, and the worker goes on. Heartbeats never stop."""
    worker = start(disk=disk)
    worker.required.extend(disk)

    worker.end(1)
    assert worker.run(passes=3) == []
    assert list(job_processor.get_active_jobs_snapshot()) == [2]  # the running job is left alone
    assert (worker.asks, worker.heartbeats) == (1, 4)  # once it is known to be due, the manager is not asked again

    worker.end(2)
    assert worker.run(passes=2) == ['install', 'card check', 'claim 3', 'claim 4']


def test_a_version_that_cannot_be_installed_holds_jobs_back_only_once(start):
    """#777: after a drain without an install the cards are kept busy; the install is still tried in a gap."""
    worker = start()
    worker.outcome = Outcome.FAILED
    worker.end(1)
    assert worker.run() == []
    worker.end(2)
    assert worker.run(passes=2) == ['install', 'claim 3', 'claim 4']

    worker.now += blender_wait.BACKOFF_MAX
    worker.end(3)
    assert worker.run() == ['claim 5']  # job 4 still runs: no second drain, no ask
    assert worker.asks == 1

    worker.end(4)
    worker.end(5)
    assert worker.run()[0] == 'install'


def test_an_install_from_the_queue_also_comes_before_the_card_check(start, monkeypatch):
    """#777: a job that ends soon after a heartbeat wakes the loop: no new heartbeat, the queued install runs first."""
    worker = start()
    worker.end(1)
    assert worker.run() == []
    worker.end(2)
    monkeypatch.setattr(poll_wake, 'last_wait_timed_out', lambda: False)
    monkeypatch.setattr(poll_wake, 'heartbeat_due', lambda _interval: False)
    assert worker.run(passes=2) == ['install', 'card check', 'claim 3', 'claim 4']


def test_a_render_that_does_not_end_holds_the_other_card_back_for_an_hour_at_most(start, caplog):
    """#777: after an hour the free card is used again, for good; the version is still installed in a gap."""
    worker = start()
    worker.end(1)
    assert worker.run() == []
    began = worker.now - 5
    worker.now = began + version_drain.MAX_DRAIN_SECONDS - 5
    assert worker.run() == []
    assert worker.run() == ['claim 3']
    worker.end(3)
    assert worker.run() == ['claim 4']  # no second drain
    assert len([r for r in caplog.records if 'within an hour' in r.getMessage()]) == 1

    worker.end(2)
    worker.end(4)
    assert worker.run() == ['install', 'card check', 'claim 5']


@pytest.mark.parametrize('stopping, asked', [(False, ['4.5.8']), (True, [])], ids=['no-answer', 'shutdown'])
def test_a_manager_that_does_not_answer_is_asked_once_per_pass(start, monkeypatch, stopping, asked):
    """#777: an ask can take 20 s, so the second missing version is not asked about after a failed one, and none
    once the worker shuts down, which also claims nothing more."""
    start()
    version_sync.queue_pending_downloads([{'version': VERSION}, {'version': OTHER}])
    calls = []
    monkeypatch.setattr(blender_from_manager, 'ask_state', lambda version, _platform: calls.append(version) or (None, None))
    stop = threading.Event()
    if stopping:
        stop.set()

    assert version_drain.holds_claims(stop) is stopping
    assert calls == asked


def test_no_queued_install_starts_once_the_worker_shuts_down(start, monkeypatch):
    """#777: the shutdown arrives during the heartbeat of the idle pass: the queued install is left alone."""
    worker = start()
    worker.end(1)
    worker.end(2)
    stop = threading.Event()
    monkeypatch.setattr(agent, '_shutdown_event', stop)
    monkeypatch.setattr(system_monitor, 'send_heartbeat', lambda **_kwargs: stop.set())
    assert worker.run() == []
    assert version_sync.pending_versions() == [VERSION]


def test_a_build_the_manager_still_fetches_holds_nothing_back_until_it_is_ready(start):
    """#777: with the manager fetching, a free card is used at once and the manager is asked at the usual pace."""
    worker = start()
    worker.manager = 'fetching'
    worker.end(1)
    assert worker.run() == ['claim 3']
    worker.now -= 5
    worker.end(2)
    assert worker.run() == ['claim 4']
    assert worker.asks == 1  # the next ask is due after 5 s

    worker.manager = 'ready'
    worker.end(3)
    assert worker.run() == []
    assert worker.asks == 2


def test_a_worker_with_one_slot_goes_on_as_before(start):
    """#777: its job ends, the install runs in that gap; the manager is never asked while it renders."""
    worker = start(cards=1)
    worker.run(passes=2)
    assert worker.asks == 0
    worker.end(1)
    assert worker.run() == ['install', 'card check', 'claim 2']


def test_a_version_no_longer_required_ends_the_drain(start):
    """#777: the admin removes the version while the worker waits for its last job: the free card is used again."""
    worker = start()
    worker.end(1)
    assert worker.run() == []
    worker.required = []
    worker.disk.append(OTHER)
    worker.required.append(OTHER)
    assert worker.run() == ['claim 3']


def test_a_due_benchmark_and_a_drain_do_not_block_each_other(start, mocker):
    """#777: a benchmark that waits for the busy card already holds claims back, so no drain starts beside it; the
    install runs in the idle moment, and the benchmark then goes first."""
    worker = start()
    step = mocker.patch('sethlans_worker_agent.benchmark.pump.step', return_value=(True, None))
    worker.end(1)
    assert worker.run() == []
    assert worker.asks == 0
    worker.end(2)
    assert worker.run() == ['install', 'card check']
    step.return_value = (False, None)
    assert worker.run() == ['claim 3']


def test_a_pause_during_the_drain_changes_nothing(start):
    """#777: the paused worker installs once its job has ended, and takes jobs again only after Resume."""
    worker = start()
    worker.end(1)
    assert worker.run() == []
    job_processor.worker_pause._event.set()
    worker.end(2)
    assert worker.run() == ['install', 'card check']
    job_processor.worker_pause._event.clear()
    assert worker.run() == ['claim 3']
