# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-3a, BM-4, BM-5: the benchmark step of a loop pass: when a benchmark starts and when claims wait."""
import sys
import threading

import pytest

# The agent module does argparse at import time, which would consume pytest's argv.
_saved_argv = sys.argv
sys.argv = ['agent-test-runner']
try:
    from sethlans_worker_agent import agent as agent_module  # noqa: E402
finally:
    sys.argv = _saved_argv

from sethlans_worker_agent import agent_loop, job_processor  # noqa: E402
from sethlans_worker_agent.benchmark import due, pump, runner  # noqa: E402
from sethlans_worker_agent.capacity import WorkerCapacity  # noqa: E402
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER  # noqa: E402
from tests.unit.worker.benchmark._bench import live, row_of  # noqa: E402
from tests.unit.worker.executors._fakes import key  # noqa: E402


@pytest.fixture
def env(monkeypatch, mocker):
    """A capacity of two cards and a CPU slot, an answer without rows, the default Blender installed; ``started`` spies."""
    profile, devices = live(monkeypatch)
    capacity = WorkerCapacity(profile)
    job_processor._capacity = capacity
    due.record_answer([], 1)
    monkeypatch.setattr(pump.api_benchmark, 'get_default_version', lambda: '4.5.3')
    mocker.patch.object(pump.tool_manager_instance, 'get_blender_executable_path', return_value='blender')
    started = []
    thread = mocker.Mock(spec=threading.Thread)
    monkeypatch.setattr(runner, 'start', lambda run: started.append(run.device['device_key']) or thread)
    return capacity, devices, started, thread


def test_nothing_starts_before_an_answer_carried_the_epoch(env):
    """BM-4: no answer, no worker row to report to: no benchmark, and no claim held back."""
    due.reset_for_tests()
    assert pump.step(threading.Event()) == (False, None) and env[2] == []


def test_the_first_due_device_starts_and_claims_wait_also_while_the_gate_is_closed(env):
    """BM-4, BM-5: cards in address order first; the start check does not ask the (full) capacity gate."""
    capacity, _, started, thread = env
    assert capacity.is_full()  # nothing has passed: the capacity gate reports full
    assert pump.step(threading.Event()) == (True, thread)
    assert started == [key(0)] and capacity.gpu_assignments_snapshot() == {key(0): BENCH_OWNER}


def test_a_running_benchmark_holds_claims_and_starts_no_second(env):
    """BM-5: one at a time; the loop goes on with heartbeats."""
    runner._set_running(True)
    assert pump.step(threading.Event()) == (True, None) and env[2] == []


def test_a_busy_device_waits_for_its_job_and_starts_on_the_first_pass_after_the_release(env):
    """BM-4, BM-5: a running job finishes first; claims wait meanwhile; the free device of the same pass goes first."""
    capacity, devices, started, thread = env
    due.record_answer([row_of(devices[0]), row_of(devices[1])], 1)  # only cpu is due
    capacity._cpu_slot_job_id = 9
    assert pump.step(threading.Event()) == (True, None) and started == []
    capacity.release_slot(9)
    assert pump.step(threading.Event()) == (True, thread) and started == ['cpu']


def test_the_default_blender_missing_parks_every_device_and_holds_nothing_back(env, caplog):
    """BM-3a: parked devices are listed with the reason, logged once, and do not stop claims."""
    pump.tool_manager_instance.get_blender_executable_path.return_value = None
    assert pump.step(threading.Event()) == (False, None) and pump.step(threading.Event()) == (False, None)
    assert [entry['device_key'] for entry in due.parked_snapshot()] == [key(0), key(1), 'cpu']
    assert {entry['reason'] for entry in due.parked_snapshot()} == {pump.NO_VERSION}
    assert sum('is not run' in record.message for record in caplog.records) == 3
    assert env[2] == []


def test_a_retained_owner_and_a_refused_device_are_parked_and_the_others_start(env):
    """BM-3a: a restart-only hold and the 4xx state park their device; a parked device does not stop the others."""
    capacity, devices, started, thread = env
    capacity._gpu_assignments[key(0)] = -8
    due.note_outcome(devices[1], 'rejected')
    assert pump.step(threading.Event()) == (True, thread) and started == ['cpu']
    assert {entry['device_key'] for entry in due.parked_snapshot()} == {key(0), key(1)}


def test_every_device_parked_holds_no_claim(env):
    """BM-5: only a device that is due and not parked holds claims back."""
    capacity, devices, _, _ = env
    capacity._gpu_assignments.update({key(0): -8, key(1): -9})
    capacity._cpu_slot_job_id = -10
    assert pump.step(threading.Event()) == (False, None)


def test_the_gate_is_refreshed_from_the_stored_rows_each_pass(env):
    """BM-10: a ``done`` row clears its device for the live signature."""
    capacity, devices, _, _ = env
    due.record_answer([row_of(devices[1])], 1)
    pump.step(threading.Event())
    assert capacity.reserve_for_job(1, 'GPU').card_keys == (key(1),)


def test_the_loop_registers_the_thread_and_makes_no_claim_while_a_benchmark_is_due(mocker):
    """BM-5: ``agent_loop`` waits instead of claiming, and the benchmark thread is joined at a shutdown."""
    thread = mocker.Mock(spec=threading.Thread)
    mocker.patch.object(agent_loop.benchmark_pump, 'step', return_value=(True, thread))
    mocker.patch('sethlans_worker_agent.job_processor.get_active_jobs_snapshot', return_value={})
    mocker.patch('sethlans_worker_agent.job_processor.maybe_assert_gpu_list_unchanged')
    mocker.patch('sethlans_worker_agent.agent._should_skip_polling', return_value=None)
    mocker.patch('sethlans_worker_agent.version_sync.process_pending_downloads')
    mocker.patch('sethlans_worker_agent.version_sync.process_pending_removals')
    mocker.patch('sethlans_worker_agent.system_monitor.send_heartbeat')
    wait = mocker.patch('sethlans_worker_agent.poll_wake.wait')
    claim = mocker.patch('sethlans_worker_agent.job_processor.get_and_claim_job')
    full = mocker.patch('sethlans_worker_agent.job_processor.capacity_is_full')
    agent_loop._run_loop_iteration(7)
    claim.assert_not_called()
    full.assert_not_called()
    wait.assert_called_once()
    assert thread in agent_module._active_threads
    agent_module._active_threads.remove(thread)


def test_after_an_unstoppable_blender_no_benchmark_starts_and_the_devices_say_why(env):
    """BM-6: the worker must be restarted; every device is listed as parked with that reason, claims go on."""
    due.set_stuck()
    assert pump.step(threading.Event()) == (False, None) and env[2] == []
    assert {entry['reason'] for entry in due.parked_snapshot()} == {pump.STUCK}
