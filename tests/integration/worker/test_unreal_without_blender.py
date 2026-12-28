# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#776: a worker without a required Blender version still asks for Unreal jobs, and for no Blender jobs.

Passes of ``agent_loop._run_loop_iteration`` with the real polling gate, benchmark step, capacity gate and poll
parameters (``unreal_bridge`` -> ``capabilities``). The heartbeat, the card check, the installs, the poll
request and the wait are faked. That the manager answers a poll without ``available_versions`` with no Blender
job is ``tests/integration/manager/test_unreal_poll_routing.py``. No network, no sleep.
"""
import logging
import types

import pytest

from sethlans_worker_agent import (
    agent_loop, api_handler, blender_wait, config, config_unreal, hold, job_processor, manager_state, system_monitor,
)
from sethlans_worker_agent.cards import unreal_cards
from sethlans_worker_agent.tool_manager import tool_manager_instance
from tests._unreal_worker_state import (  # noqa: F401
    BUILD_58, enable_unreal, reachable, unreal_runtime_reset,
)
from tests.unit.worker.executors._fakes import install_capacity, key, reset_executor_state

pytestmark = pytest.mark.usefixtures('unreal_runtime_reset')

SHARE = r'\\nas.lan\sethlans'
OLD = '4.2.1'  # installed and reported, but the manager does not require it any more


@pytest.fixture
def worker(mocker, monkeypatch):
    """A registered, idle worker with Unreal ready, one free card and no required Blender version."""
    reset_executor_state()
    mocker.patch.object(system_monitor, '_versions_ready', False)
    mocker.patch.object(system_monitor, '_answered_blenders', frozenset({OLD}))
    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders', return_value=[{'version': OLD}])
    mocker.patch.object(system_monitor, 'send_heartbeat')
    mocker.patch.object(system_monitor, 'report_new_installs', return_value=False)
    mocker.patch.object(job_processor, 'maybe_assert_gpu_list_unchanged')
    for name in ('process_pending_downloads', 'process_pending_removals'):
        mocker.patch(f'sethlans_worker_agent.version_sync.{name}')
    monkeypatch.setattr(hold, 'verdict', lambda: None)
    monkeypatch.setattr(agent_loop, '_unreal_only_logged', False)
    monkeypatch.setattr(unreal_cards, 'current_keys', lambda cached_only=True: (key(0),))
    enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE))
    state = types.SimpleNamespace(capacity=install_capacity(gpu_slot_count=1, cpu_slot_count=1))
    state.poll = mocker.patch.object(api_handler, 'poll_for_available_jobs', return_value=None)
    state.wait = mocker.patch('sethlans_worker_agent.poll_wake.wait')
    yield state
    reset_executor_state()


def _pass():
    agent_loop._run_loop_iteration(worker_id=1)


def _blender_lines(caplog, level):
    return [r.getMessage() for r in caplog.records
            if r.name == agent_loop.__name__ and r.levelno == level and 'Blender versions' in r.getMessage()]


def test_the_poll_asks_for_unreal_and_reports_no_blender(worker):
    """#776: Unreal jobs are asked for at the normal polling pace. The Blender still on disk, which the manager
    does not require, is not offered, so the manager has no Blender job for this poll."""
    _pass()

    params = worker.poll.call_args.args[0]
    assert (params['renderers'], params['unreal_builds']) == ('BLENDER,UNREAL', BUILD_58)
    assert 'available_versions' not in params
    assert worker.wait.call_args.args[0] == config.JOB_POLLING_INTERVAL_SECONDS


@pytest.mark.parametrize('why', ['switched-off', 'share-unreachable', 'no-free-card'])
def test_nothing_is_polled_while_unreal_cannot_take_a_job(worker, monkeypatch, caplog, why):
    """#776: without Unreal the worker does as before: no request, the heartbeat wait, the same line every pass."""
    if why == 'switched-off':
        monkeypatch.setattr(config_unreal, 'ENABLED', False)
    elif why == 'share-unreachable':
        enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE, ok=False))
    else:
        worker.capacity.reserve_for_job(41, 'GPU')

    _pass()
    _pass()

    worker.poll.assert_not_called()
    assert [call.args[0] for call in worker.wait.call_args_list] == [config.HEARTBEAT_INTERVAL_SECONDS] * 2
    assert _blender_lines(caplog, logging.WARNING) == [
        "No required Blender versions installed yet. Skipping job poll."] * 2


@pytest.mark.parametrize('held_by', ['pause', 'refused-token', 'pending', 'outside-hours', 'in-use', 'benchmark'])
def test_what_holds_the_worker_holds_unreal_too(worker, mocker, monkeypatch, held_by):
    """#776: every other reason to take no jobs keeps both kinds back."""
    if held_by in ('pause', 'outside-hours', 'in-use'):
        verdict = {'pause': hold.PAUSED, 'outside-hours': hold.OUTSIDE_HOURS, 'in-use': hold.IN_USE}[held_by]
        monkeypatch.setattr(hold, 'verdict', lambda: verdict)
    elif held_by == 'refused-token':
        mocker.patch.object(api_handler, 'is_auth_failed', return_value=True)
    elif held_by == 'pending':
        manager_state.set_state(manager_state.PENDING)
    else:
        mocker.patch('sethlans_worker_agent.benchmark.pump.step', return_value=(True, None))

    _pass()

    worker.poll.assert_not_called()


def test_the_wait_is_cut_for_the_next_ask_while_the_manager_fetches_blender(worker):
    """#776: polling for Unreal does not delay Blender: the next pass comes when the manager is to be asked again."""
    blender_wait.record_wait('4.5.8', 'fetching', retry_after=3)

    _pass()

    worker.poll.assert_called_once()
    assert worker.wait.call_args.args[0] == pytest.approx(3, abs=0.5)


def test_the_log_says_once_that_only_unreal_jobs_are_taken(worker, mocker, caplog):
    """#776: one line when it starts, none per poll or while the Unreal job renders, and one again after a Blender
    was ready in between."""
    _pass()
    _pass()
    worker.capacity.reserve_unreal_card(42, key(0))
    _pass()
    assert worker.poll.call_count == 2  # the only card is taken: no request
    assert len(_blender_lines(caplog, logging.WARNING)) == 1

    worker.capacity.release_slot(42)
    ready = mocker.patch.object(system_monitor, 'are_versions_ready', return_value=True)
    _pass()
    assert worker.poll.call_args.args[0]['available_versions'] == OLD
    ready.return_value = False
    _pass()
    assert len(_blender_lines(caplog, logging.WARNING)) == 2


def test_the_log_says_it_again_when_unreal_comes_back(worker, monkeypatch, caplog):
    """#776: the share drops out (the skip is logged) and returns: "Unreal jobs only" is said a second time."""
    for ok in (True, False, True, True):
        enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE, ok=ok))
        _pass()

    only = "No required Blender versions installed yet. Asking for Unreal jobs only until one is."
    skipped = "No required Blender versions installed yet. Skipping job poll."
    assert _blender_lines(caplog, logging.WARNING) == [only, skipped, only]
