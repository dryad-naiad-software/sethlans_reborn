# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#400: the poll offers only Blender versions the manager's claim check accepts (main loop passes).

The manager refuses a claim when the version is missing from the worker's last heartbeat
(``BlenderStrategy.claim_rejection``). The poll therefore advertises installed versions that the
last answered heartbeat listed, and a version installed during a loop pass is reported in a second
heartbeat before that pass's poll. Loop passes of ``agent._run_loop_iteration`` run with the real
``system_monitor.send_heartbeat``, ``report_new_installs`` and ``job_processor._build_poll_params``;
the disk, the manager's heartbeat answer and the installs are faked. No network, no sleep.
"""
import logging
import sys
import types

import pytest

from sethlans_worker_agent import api_handler, config, job_processor, poll_wake, system_monitor
from sethlans_worker_agent.tool_manager import tool_manager_instance

# The agent module does argparse at import time, which would consume pytest's argv.
_saved_argv = sys.argv
sys.argv = ['agent-test-runner']
try:
    from sethlans_worker_agent import agent as agent_module  # noqa: E402
finally:
    sys.argv = _saved_argv

OLD, VERSION, LATER = '4.2.1', '4.5.8', '5.0.1'


def _patch_heartbeat_parts(mocker):
    for name in ('_get_ui_url', '_add_unreal_payload', '_add_active_job_ids'):
        mocker.patch.object(system_monitor, name, return_value=None)
    mocker.patch.object(system_monitor, '_get_ui_cert_fingerprint', return_value='')
    mocker.patch.object(system_monitor.card_payload, 'add_to')
    mocker.patch.object(system_monitor.card_choice, 'apply_manager_dismissals')
    mocker.patch.object(system_monitor.card_remote, 'handle_response')
    mocker.patch('sethlans_worker_agent.config.get_schedule_config', return_value={})


def _patch_loop_parts(mocker, state):
    state.pending = mocker.patch('sethlans_worker_agent.version_sync.process_pending_downloads')
    mocker.patch('sethlans_worker_agent.version_sync.process_pending_removals')
    mocker.patch('sethlans_worker_agent.job_processor.get_active_jobs_snapshot', return_value={})
    mocker.patch('sethlans_worker_agent.job_processor.maybe_assert_gpu_list_unchanged')
    mocker.patch('sethlans_worker_agent.job_processor.capacity_is_full', return_value=False)
    mocker.patch('sethlans_worker_agent.agent._should_skip_polling', return_value=None)
    clock = types.SimpleNamespace(t=1000.0)
    mocker.patch.object(poll_wake, '_clock', lambda: clock.t)

    def end_of_pass(*args):  # the loop's wait: a full polling interval passes, so the next pass heartbeats again
        clock.t += config.JOB_POLLING_INTERVAL_SECONDS

    mocker.patch('sethlans_worker_agent.poll_wake.wait', side_effect=end_of_pass)

    def poll(worker_id):  # what the poll advertises, and what the manager's claim check would accept
        params = job_processor._build_poll_params(['GPU'], {})
        state.advertised = [v for v in params.get('available_versions', '').split(',') if v]
        state.known_at_poll = state.known
        return None

    mocker.patch('sethlans_worker_agent.job_processor.get_and_claim_job', side_effect=poll)


@pytest.fixture
def farm(mocker, monkeypatch):
    """A registered worker (registration answered, nothing installed) and a manager that remembers
    the Blender list of the last heartbeat it answered."""
    state = types.SimpleNamespace(disk=[], known=[], answer=True, heartbeats=0, installs=[],
                                  advertised=None, known_at_poll=None)
    monkeypatch.setattr(system_monitor, 'WORKER_ID', 11)
    monkeypatch.setattr(system_monitor, '_versions_ready', False)
    monkeypatch.setattr(system_monitor, '_answered_blenders', frozenset())
    monkeypatch.setattr(system_monitor, '_last_heartbeat_answered', True)
    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders',
                        side_effect=lambda: [{'version': v, 'platform': 'windows-x64'} for v in state.disk])
    mocker.patch.object(system_monitor, 'get_system_info',
                        side_effect=lambda: {'hostname': 'w1', 'available_tools': {'blender': list(state.disk)}})
    _patch_heartbeat_parts(mocker)

    def heartbeat(payload):
        state.heartbeats += 1
        if not state.answer:
            return None
        state.known = list(payload['available_tools']['blender'])  # what claim_rejection checks
        return {'id': 11, 'required_blender_versions': [{'series': '4.5', 'version': VERSION}]}

    def sync(*args):  # each call installs the next queued version, if any
        if state.installs:
            state.disk.append(state.installs.pop(0))
        return bool(state.disk)

    mocker.patch.object(api_handler, 'send_authenticated_heartbeat', side_effect=heartbeat)
    state.sync = mocker.patch.object(system_monitor.version_sync, 'sync_versions', side_effect=sync)
    _patch_loop_parts(mocker, state)
    return state


@pytest.mark.parametrize('where', ['heartbeat-version-sync', 'queued-download'])
def test_a_blender_installed_in_the_pass_is_reported_before_the_poll(farm, caplog, where):
    """#400: Blender 4.5.8 installed after this pass's heartbeat (by its version sync, or by a download
    queued while rendering) is sent to the manager in a second heartbeat, so this pass's poll already
    offers it and its first claim is not refused (no 60 s skip)."""
    if where == 'heartbeat-version-sync':
        farm.installs.append(VERSION)
    else:
        farm.pending.side_effect = lambda: farm.disk.append(VERSION)

    with caplog.at_level(logging.INFO, logger=system_monitor.__name__):
        agent_module._run_loop_iteration(worker_id=11)

    assert farm.advertised == [VERSION] == farm.known_at_poll
    assert farm.heartbeats == 2
    assert system_monitor.are_versions_ready() is True
    assert any(f"newly installed Blender {VERSION}" in r.getMessage() for r in caplog.records)


def test_no_extra_heartbeat_when_nothing_new_is_installed(farm):
    """#400: 4.5.8 already on disk is reported by the pass's own heartbeat; no second one is sent."""
    farm.disk.append(VERSION)

    agent_module._run_loop_iteration(worker_id=11)

    assert farm.heartbeats == 1
    assert farm.advertised == [VERSION]


def test_an_unanswered_heartbeat_keeps_the_last_answered_list_until_one_is_answered(farm, monkeypatch):
    """#400: 4.5.8 is on disk but its heartbeat goes unanswered: no resend, and the poll still offers
    the last answered list (4.2.1), not 4.5.8 and not nothing. The next answered heartbeat adds it."""
    farm.disk.extend([OLD, VERSION])
    farm.known = [OLD]
    monkeypatch.setattr(system_monitor, '_answered_blenders', frozenset({OLD}))
    monkeypatch.setattr(system_monitor, '_versions_ready', True)  # since the heartbeat that listed it (#776)
    farm.answer = False

    agent_module._run_loop_iteration(worker_id=11)
    assert (farm.heartbeats, farm.advertised) == (1, [OLD])

    farm.answer = True
    agent_module._run_loop_iteration(worker_id=11)
    assert (farm.heartbeats, farm.advertised) == (2, [OLD, VERSION])
    assert set(farm.advertised) <= set(farm.known_at_poll)


def test_a_second_install_during_the_resend_is_not_offered_until_reported(farm):
    """#400: the resend's own version sync installs 5.0.1 after the resend was sent. This pass's poll
    offers 4.5.8 only, so no claim for 5.0.1 can be refused; the next pass's heartbeat reports it."""
    farm.installs.extend([VERSION, LATER])

    agent_module._run_loop_iteration(worker_id=11)
    assert farm.disk == [VERSION, LATER]
    assert (farm.heartbeats, farm.advertised, farm.known_at_poll) == (2, [VERSION], [VERSION])

    agent_module._run_loop_iteration(worker_id=11)
    assert farm.advertised == [VERSION, LATER] == farm.known_at_poll
