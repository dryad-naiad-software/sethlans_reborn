# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""WM-PA-2 (hold from the gate verdicts, once per pass) and WM-PA-4 (manager state stops polling)."""
import logging
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import agent_loop, config, hold, job_processor, manager_state, system_monitor
from sethlans_worker_agent import render_rules, worker_pause
from sethlans_worker_agent.identity import heartbeat as identity_heartbeat
from sethlans_worker_agent.render_rules import RenderRules

REAL_VERDICT = hold.verdict  # the autouse isolation fixture replaces ``hold.verdict`` in each test


@pytest.fixture
def gates(mocker):
    """Fake gates under the real verdict: inside the window, idle; returns ``(window, is_idle)`` spies."""
    mocker.patch.object(render_rules, 'current', return_value=RenderRules())
    window = mocker.patch('sethlans_worker_agent.idle_detection.schedule.is_inside_claim_window', return_value=True)
    idle = mocker.patch('sethlans_worker_agent.idle_detection.is_idle', return_value=True)
    return window, idle


class TestHoldVerdict:

    def test_nothing_holds(self, gates):
        assert REAL_VERDICT() is None

    def test_paused_wins_and_runs_no_other_check(self, gates):
        window, idle = gates
        worker_pause._event.set()
        assert REAL_VERDICT() == 'paused'
        window.assert_not_called()
        idle.assert_not_called()

    def test_outside_hours(self, gates):
        gates[0].return_value = False
        assert REAL_VERDICT() == 'outside_hours'
        gates[1].assert_not_called()

    def test_in_use(self, gates):
        gates[1].return_value = False
        assert REAL_VERDICT() == 'in_use'

    def test_a_window_that_overrides_idle_detection_is_not_in_use(self, gates, mocker):
        mocker.patch.object(render_rules, 'current', return_value=RenderRules(window={'overrides_idle_detection': True}))
        gates[1].return_value = False
        assert REAL_VERDICT() is None
        gates[1].assert_not_called()

    def test_a_save_between_two_checks_does_not_mix_old_and_new(self, gates, mocker):
        """#886: one verdict uses one set of settings."""
        before, after = RenderRules(idle_seconds=600), RenderRules(idle_seconds=60)
        mocker.patch.object(render_rules, 'current', side_effect=[before, after])
        REAL_VERDICT()
        gates[0].assert_called_once_with(before.window)
        gates[1].assert_called_once_with(before)


class TestHoldOncePerPass:

    def test_the_idle_check_runs_once_and_its_verdict_is_sent_and_gates_polling(self, gates, mocker):
        """WM-PA-2: one verdict per pass feeds the heartbeat and the polling gate (no second is_idle())."""
        gates[1].return_value = False
        mocker.patch.object(hold, 'verdict', REAL_VERDICT)
        mocker.patch.object(job_processor, 'get_active_jobs_snapshot', return_value={})
        mocker.patch.object(job_processor, 'maybe_assert_gpu_list_unchanged')
        mocker.patch.object(system_monitor, 'are_versions_ready', return_value=True)
        mocker.patch('sethlans_worker_agent.version_sync.process_pending_downloads')
        heartbeat = mocker.patch.object(system_monitor, 'send_heartbeat')
        claim = mocker.patch.object(job_processor, 'get_and_claim_job')
        mocker.patch('sethlans_worker_agent.poll_wake.wait')

        agent_loop._run_loop_iteration(worker_id=1)

        gates[1].assert_called_once()
        assert heartbeat.call_args.kwargs['hold'] == 'in_use'
        claim.assert_not_called()


class TestFreshPauseAtTheGate:

    def test_a_pause_confirmed_after_the_verdict_stops_the_claim(self, mocker):
        """WM-PA-1: Pause during the heartbeat (after this pass's verdict): nothing is claimed."""
        mocker.patch.object(job_processor, 'get_active_jobs_snapshot', return_value={})
        mocker.patch.object(job_processor, 'maybe_assert_gpu_list_unchanged')
        mocker.patch.object(system_monitor, 'are_versions_ready', return_value=True)
        mocker.patch('sethlans_worker_agent.version_sync.process_pending_downloads')
        mocker.patch('sethlans_worker_agent.poll_wake.wait')
        mocker.patch.object(system_monitor, 'send_heartbeat', side_effect=lambda **kwargs: job_processor.pause())
        claim = mocker.patch.object(job_processor, 'get_and_claim_job')

        agent_loop._run_loop_iteration(worker_id=1)

        claim.assert_not_called()


class TestHoldReachesEveryHeartbeat:

    def test_a_broken_check_is_logged_and_means_no_hold(self, gates, caplog):
        """WM-PA-2: an exception in the schedule or idle check never skips the heartbeat."""
        gates[1].side_effect = RuntimeError('probe broke')
        assert REAL_VERDICT() is None
        assert 'hold check failed' in caplog.text

    def test_registration_and_the_install_resend_carry_the_hold(self, mocker):
        """WM-PA-2: the registration heartbeat and ``report_new_installs`` send the current hold."""
        mocker.patch.object(system_monitor, 'WORKER_ID', 5)
        sent = mocker.patch('sethlans_worker_agent.api_handler.send_authenticated_heartbeat', return_value=None)
        mocker.patch.object(config, 'API_TOKEN', 'tok')
        system_monitor.register_with_manager(hold='paused')
        assert sent.call_args.args[0]['hold'] == 'paused'

        mocker.patch.object(system_monitor, '_last_heartbeat_answered', True)
        mocker.patch.object(system_monitor, 'tool_manager_instance',
                            SimpleNamespace(scan_for_local_blenders=lambda: [{'version': '4.2.3'}]))
        resend = mocker.patch.object(system_monitor, 'send_heartbeat')
        system_monitor.report_new_installs(hold='in_use')
        assert resend.call_args.kwargs['hold'] == 'in_use'

    def test_the_registering_loop_passes_the_verdict(self, mocker):
        mocker.patch.object(config, 'API_TOKEN', 'tok')
        mocker.patch.object(hold, 'verdict', return_value='paused')
        register = mocker.patch.object(system_monitor, 'register_with_manager', return_value=None)
        agent_loop._try_register_worker()
        register.assert_called_once_with(hold='paused')


class TestHeartbeatPayload:

    def test_the_heartbeat_carries_the_hold_and_null_when_none(self, mocker):
        """WM-PA-2: ``hold`` is always in the payload."""
        mocker.patch.object(system_monitor, 'WORKER_ID', 5)
        sent = mocker.patch('sethlans_worker_agent.api_handler.send_authenticated_heartbeat', return_value=None)
        system_monitor.send_heartbeat(hold='paused')
        system_monitor.send_heartbeat()
        assert [call.args[0]['hold'] for call in sent.call_args_list] == ['paused', None]


class TestManagerState:

    @pytest.mark.parametrize('answer, state', [
        ({'approval': 'pending', 'disabled': False}, 'pending'),
        ({'approval': 'accepted', 'disabled': True}, 'disabled'),
        ({'approval': 'accepted', 'disabled': False}, 'accepted'),
        ({'id': 3}, 'unknown'),
    ])
    def test_the_state_comes_from_the_heartbeat_answer(self, answer, state):
        """WM-PA-4."""
        identity_heartbeat.handle_answer(answer)
        assert manager_state.current() == state

    def test_a_change_is_logged_once(self, caplog):
        """WM-PA-4: the same answer again says nothing; a change says it once."""
        with caplog.at_level(logging.INFO):
            for _ in range(3):
                manager_state.update_from_answer({'approval': 'pending'})
            manager_state.update_from_answer({'approval': 'accepted', 'disabled': True})
        lines = [r.getMessage() for r in caplog.records if "manager's view" in r.getMessage()]
        assert len(lines) == 2 and 'Waiting for approval' in lines[0] and 'Turned off for Sethlans' in lines[1]

    @pytest.mark.parametrize('state', ['pending', 'disabled'])
    def test_pending_or_disabled_does_not_poll_but_heartbeats(self, mocker, state):
        """WM-PA-4: the heartbeat is sent, the job poll is not."""
        manager_state.set_state(state)
        mocker.patch.object(job_processor, 'get_active_jobs_snapshot', return_value={})
        mocker.patch.object(job_processor, 'maybe_assert_gpu_list_unchanged')
        mocker.patch('sethlans_worker_agent.version_sync.process_pending_downloads')
        mocker.patch('sethlans_worker_agent.poll_wake.wait')
        heartbeat = mocker.patch.object(system_monitor, 'send_heartbeat')
        poll = mocker.patch.object(job_processor, 'get_and_claim_job')

        agent_loop._run_loop_iteration(worker_id=1)

        heartbeat.assert_called_once()
        poll.assert_not_called()
        assert agent_loop._should_skip_polling(None) == config.HEARTBEAT_INTERVAL_SECONDS

    def test_accepted_polls(self, mocker):
        mocker.patch.object(system_monitor, 'are_versions_ready', return_value=True)
        manager_state.set_state('accepted')
        assert agent_loop._should_skip_polling(None) is None

    def test_an_unregistered_worker_without_a_token_is_not_enrolled(self, mocker):
        """WM-PA-4: no saved token shows as not enrolled."""
        mocker.patch.object(config, 'API_TOKEN', '')
        mocker.patch.object(system_monitor, 'register_with_manager', return_value=None)
        agent_loop._try_register_worker()
        assert manager_state.current() == 'not_enrolled'
        assert manager_state.TEXTS['not_enrolled'] == 'Not enrolled'
