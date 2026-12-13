# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Re-poll at once in the main loop (RP-4, RP-6): the burst of passes after a claim and the heartbeat rate.

``agent_loop._run_loop_iteration`` with the poll, the heartbeat and the pending work faked and
``poll_wake.wait`` replaced by a spy; ``poll_wake``'s clock is injected. No sleep, no network.
"""
import sys
import types

import pytest

_saved_argv = sys.argv
sys.argv = ['agent-test-runner']
try:
    from sethlans_worker_agent import agent as agent_module
finally:
    sys.argv = _saved_argv

from sethlans_worker_agent import (  # noqa: E402
    agent_loop, blender_wait, config, hold, job_processor, poll_wake, system_monitor,
)

INTERVAL = config.JOB_POLLING_INTERVAL_SECONDS
REAL_WAIT = poll_wake.wait


@pytest.fixture
def loop(mocker, monkeypatch):
    """A pass whose poll claims a job (``state.claims`` False: finds nothing); a one-slot capacity."""
    state = types.SimpleNamespace(now=types.SimpleNamespace(t=1000.0), claims=True, full=False, skip=None)
    monkeypatch.setattr(poll_wake, '_clock', lambda: state.now.t)
    mocker.patch.object(job_processor, 'get_active_jobs_snapshot', return_value={})
    mocker.patch.object(job_processor, 'maybe_assert_gpu_list_unchanged')
    mocker.patch.object(job_processor, 'get_worker_capacity', return_value=types.SimpleNamespace(total=1))
    mocker.patch.object(job_processor, 'capacity_is_full', side_effect=lambda: state.full)
    mocker.patch.object(job_processor, 'get_and_claim_job',
                        side_effect=lambda worker_id: types.SimpleNamespace(is_alive=lambda: True) if state.claims else None)
    mocker.patch('sethlans_worker_agent.version_sync.process_pending_downloads')
    mocker.patch('sethlans_worker_agent.version_sync.process_pending_removals')
    state.skip_check = mocker.patch.object(agent_module, '_should_skip_polling', side_effect=lambda h: state.skip)
    state.heartbeat = mocker.patch.object(system_monitor, 'send_heartbeat')
    state.wait = mocker.patch('sethlans_worker_agent.poll_wake.wait')
    return state


def _waits(loop, passes):
    for _ in range(passes):
        agent_loop._run_loop_iteration(worker_id=1)
    return [call.args[0] for call in loop.wait.call_args_list]


def test_a_claim_makes_the_next_pass_poll_with_no_wait_then_one_normal_wait(loop):
    """RP-4: with one slot, two passes follow a claim with a wait of 0; the third waits the normal interval,
    and the burst then starts over."""
    assert _waits(loop, 4) == [0, 0, INTERVAL, 0]


@pytest.mark.parametrize('how', ['nothing-claimed', 'skipped', 'capacity-full'])
def test_a_pass_that_does_not_claim_ends_the_burst(loop, how):
    """RP-4: a pass that claims nothing, skips, or finds capacity full waits normally and resets the count."""
    agent_loop._run_loop_iteration(worker_id=1)  # a claim: burst count 1
    assert poll_wake._burst == 1
    loop.claims = how != 'nothing-claimed'
    loop.skip = 30 if how == 'skipped' else None
    loop.full = how == 'capacity-full'

    agent_loop._run_loop_iteration(worker_id=1)

    assert poll_wake._burst == 0
    assert loop.wait.call_args.args[0] != 0


def test_a_re_poll_sends_no_heartbeat_but_still_works_out_the_hold_and_the_skip_checks(loop, mocker):
    """RP-6: a second pass within the polling interval sends no heartbeat; its own hold verdict still runs and
    feeds the skip check; after the interval the heartbeat is sent again."""
    verdict = mocker.patch.object(hold, 'verdict', return_value='in_use')

    agent_loop._run_loop_iteration(worker_id=1)
    loop.now.t += INTERVAL - 1
    agent_loop._run_loop_iteration(worker_id=1)

    assert loop.heartbeat.call_count == 1
    assert verdict.call_count == 2
    assert [c.args for c in loop.skip_check.call_args_list] == [('in_use',), ('in_use',)]

    loop.now.t += 1
    agent_loop._run_loop_iteration(worker_id=1)
    assert loop.heartbeat.call_count == 2


def test_a_heartbeat_sent_by_the_install_report_counts(loop, mocker):
    """RP-6: a heartbeat that ``report_new_installs`` sent 2 s into the pass counts: an interval minus 1 s after it
    no heartbeat is due, though the pass's own was longer ago than the interval."""
    def resend(**kwargs):
        loop.now.t += 2
        return True

    report = mocker.patch.object(system_monitor, 'report_new_installs', side_effect=resend)
    agent_loop._run_loop_iteration(worker_id=1)
    report.side_effect = lambda **kwargs: False
    loop.now.t += INTERVAL - 1

    agent_loop._run_loop_iteration(worker_id=1)

    assert loop.heartbeat.call_count == 1


@pytest.fixture
def timed(loop, monkeypatch):
    """The real ``poll_wake.wait`` over a fake event: each wait ends after ``loop.elapsed`` seconds on the clock,
    by a wake (``loop.woken``) or by running out. The elapsed time is over the 0.5 s floor, so no hold."""
    loop.wait.side_effect = REAL_WAIT
    loop.elapsed, loop.woken = 0.6, False

    def event_wait(timeout):
        loop.now.t += loop.elapsed
        return loop.woken

    monkeypatch.setattr(poll_wake, '_event', types.SimpleNamespace(wait=event_wait, clear=lambda: None, set=lambda: None))
    loop.claims = False
    return loop


def _two_passes(loop):
    agent_loop._run_loop_iteration(worker_id=1)
    agent_loop._run_loop_iteration(worker_id=1)
    return loop.heartbeat.call_count


def test_a_pass_after_a_wait_cut_short_by_the_blender_ask_sends_the_heartbeat(timed):
    """RP-6: a 2 s manager hint (real ``blender_wait.record_wait``) cuts the wait; the cut wait runs out and the
    next pass, inside the polling interval, heartbeats (the version sync runs in it)."""
    blender_wait.record_wait('4.5.8', 'fetching', retry_after=2)
    timed.elapsed = 2

    assert _two_passes(timed) == 2
    assert timed.wait.call_args_list[0].args[0] < INTERVAL


@pytest.mark.parametrize('how', ['wake', 'burst'])
def test_a_pass_after_a_wake_or_a_burst_inside_the_interval_sends_none(timed, how):
    """RP-6: a re-poll after a wake, or after the no-wait burst wait, within the interval sends no heartbeat."""
    timed.woken = how == 'wake'
    timed.claims = how == 'burst'

    assert _two_passes(timed) == 1


def test_a_wake_after_a_long_gap_still_sends_the_heartbeat(timed):
    """RP-6: a wake that ends the wait after more than the polling interval finds the heartbeat due."""
    timed.woken, timed.elapsed = True, INTERVAL + 1

    assert _two_passes(timed) == 2
