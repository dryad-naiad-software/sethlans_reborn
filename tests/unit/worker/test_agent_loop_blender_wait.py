# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The main loop wakes when a manager wait's next ask is due (D10, BS-WK-10).

``agent._run_loop_iteration`` with the heartbeat, card check and pending work faked, the polling gate
answering "skip for the heartbeat interval" (no Blender installed yet) and ``blender_wait``'s clock
injected: the loop's wait is read from ``poll_wake.wait``. No sleep, no network.
"""
import sys
import types

import pytest

from sethlans_worker_agent import blender_wait

# The agent module does argparse at import time, which would consume pytest's argv.
_saved_argv = sys.argv
sys.argv = ['agent-test-runner']
try:
    from sethlans_worker_agent import agent as agent_module  # noqa: E402
finally:
    sys.argv = _saved_argv

HEARTBEAT = 30


@pytest.fixture
def loop(mocker, monkeypatch):
    """One loop pass with no Blender installed; returns the wait spy and the injected clock."""
    now = types.SimpleNamespace(t=1000.0)
    monkeypatch.setattr(blender_wait, '_clock', lambda: now.t)
    state = types.SimpleNamespace(now=now, active={})
    mocker.patch('sethlans_worker_agent.job_processor.get_active_jobs_snapshot', side_effect=lambda: state.active)
    state.heartbeat = mocker.patch('sethlans_worker_agent.system_monitor.send_heartbeat')
    mocker.patch('sethlans_worker_agent.job_processor.maybe_assert_gpu_list_unchanged')
    mocker.patch('sethlans_worker_agent.version_sync.process_pending_downloads')
    mocker.patch('sethlans_worker_agent.version_sync.process_pending_removals')
    mocker.patch('sethlans_worker_agent.agent._should_skip_polling', return_value=HEARTBEAT)
    state.wait = mocker.patch('sethlans_worker_agent.poll_wake.wait')
    return state


@pytest.mark.parametrize('waiting, busy, wait', [
    (True, False, 5),
    (False, False, HEARTBEAT),
    (True, True, HEARTBEAT),
], ids=['ask-due-in-5s', 'no-manager-wait', 'rendering'])
def test_the_loop_wakes_for_the_next_ask_only_while_idle(loop, waiting, busy, wait):
    """D10: with a manager wait due in 5 s and a 30 s heartbeat wait, an idle worker's loop waits 5 s (its
    next pass sends the heartbeat version sync runs in); with no wait, or while rendering, it waits the
    normal 30 s. One heartbeat per pass either way."""
    if waiting:
        blender_wait.record_wait('4.5.8', 'fetching')  # first answer: next ask in 5 s
    if busy:
        loop.active = {7: {'blender_version': '4.2.19'}}

    agent_module._run_loop_iteration(worker_id=1)

    loop.wait.assert_called_once_with(pytest.approx(wait), agent_module._shutdown_event)
    loop.heartbeat.assert_called_once()
