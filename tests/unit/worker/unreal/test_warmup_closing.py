# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unreal crashed in the end of its Python right after a good warm-up, and the job failed (#820).

A warm-up that had finished counts although Unreal crashes while it closes. The process runner decides when a launch
ends and why, so it runs here for real over a fake process; the lines are Unreal's own.
"""
import json

import pytest

from sethlans_worker_agent.unreal_executor import log_validation, warmup_end
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from sethlans_worker_agent.unreal_executor.phases import PhaseRun
from sethlans_worker_agent.unreal_executor.runner_types import WARMUP_SUCCESS
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests.unit.worker.unreal._process_runner_world import World
from tests.unit.worker.unreal.test_warmup_peak import ue_flow

MAX_BYTES = 1 << 20
DONE = 'LogPython: [Warm] done, quitting'
CRASH = ['LogExit: Preparing to exit.', 'LogCore: === Critical error: ===',
         'Unhandled Exception: SIGSEGV: invalid attempt to write memory at address 0x0000700d35e0c718']
LOST_VULKAN = 'LogVulkanRHI: Error: VulkanRHI::vkQueueSubmit(Queue) failed, VkResult=-4'
LOST_D3D12 = 'LogD3D12RHI: Error: GPU crash detected: - Device 0 Removed: DXGI_ERROR_DEVICE_HUNG'
OTHER_VULKAN = 'LogVulkanRHI: Error: VulkanRHI::vkAllocateMemory(Device) failed, VkResult=-2'

HANGING = 'LogRendererCore: Error: GameThread timed out waiting for RenderThread after 120.00 secs'


def ended(tmp_path, *chunks, exit_code=None, result='{"ok": true}', **spec):
    """A warm-up launch whose log grows by one of ``chunks`` a tick; with ``exit_code`` it then ends by itself."""
    world = World(tmp_path)
    for tick, lines in enumerate(chunks, 1):
        world.steps[tick] = lambda lines=lines: world.log(*lines)
    if exit_code is not None:
        last, start = world.steps[len(chunks)], world.popen
        world.steps[len(chunks)] = lambda: (last(), setattr(world.root, 'alive', False))

        def popen(args, **kwargs):
            process = start(args, **kwargs)
            process.exit_code = exit_code
            return process
        world.popen = popen
    spec = world.spec(success_marker=WARMUP_SUCCESS, fatal_rules=log_validation.fatal_rules(), **spec)
    outcome = world.run(spec)
    if result is not None:
        (tmp_path / 'result.json').write_text(result, encoding='utf-8')
    return PhaseRun('warmup', 1, outcome, spec.log_path)


def warnings_of(run, tmp_path):
    summary = Summary()
    warmup_end.check(run, tmp_path / 'result.json', summary, MAX_BYTES)
    return summary.warnings()


@pytest.mark.parametrize('chunks, exit_code, reason', [
    ([[DONE], CRASH], None, 'fatal'), ([[DONE, *CRASH]], None, 'fatal'), ([[DONE, *CRASH]], 139, 'fatal'),
], ids=['seen one after the other', 'seen at once', 'already gone'])
def test_a_crash_while_unreal_closes_leaves_a_good_warm_up_good(tmp_path, chunks, exit_code, reason):
    """#820."""
    run = ended(tmp_path, *chunks, exit_code=exit_code)
    assert run.outcome.reason == reason and run.outcome.fatal_rule == 'critical_error'
    assert warnings_of(run, tmp_path) == (warmup_end.CRASHED,)


@pytest.mark.parametrize('chunks', [
    [CRASH], [[*CRASH, DONE]], [[DONE, LOST_VULKAN, *CRASH]], [[DONE], [*CRASH, LOST_D3D12]],
    [[OTHER_VULKAN, DONE], CRASH], [[LOST_VULKAN, DONE, *CRASH]],
    [[DONE, HANGING, *CRASH]],
], ids=['before the end', 'the end after the crash', 'a lost card on Linux', 'a lost card on Windows',
        'another fault of the card before the end', 'a lost card before the end', 'a hanging card'])
def test_a_crash_before_the_end_or_of_the_card_fails(tmp_path, chunks):
    """#820."""
    with pytest.raises(JobFailure, match='fatal log line'):
        warnings_of(ended(tmp_path, *chunks), tmp_path)


@pytest.mark.parametrize('result', [None, '{"ok": false}', '{"ok": 1}', '{', '[]'],
                         ids=['none', 'failed', 'no truth value', 'cut off', 'no object'])
def test_a_crash_without_a_good_result_fails(tmp_path, result):
    """#820: the script writes it after its last line, so a crash in between leaves none."""
    with pytest.raises(JobFailure, match='critical_error'):
        warnings_of(ended(tmp_path, [DONE], CRASH, result=result), tmp_path)


@pytest.mark.parametrize('what', ['card_report', 'memory_ran_out', 'zen_ok', 'log', 'card'])
def test_what_else_is_known_about_the_launch_still_fails_it(tmp_path, what):
    """#820: the driver's report, a full card, another cache than the worker's own, a log that cannot be read,
    a card that Unreal never named."""
    run = ended(tmp_path, [DONE], CRASH)
    if what == 'card_report':
        run.outcome.card_report = 'Xid 109'
    elif what == 'card':
        run.outcome.adapter_found, run.outcome.adapter_chosen = True, None
    elif what == 'log':
        run.log_path = tmp_path / 'gone.log'
    else:
        setattr(run, what, what == 'memory_ran_out')
    with pytest.raises(JobFailure):
        warnings_of(run, tmp_path)


def test_a_warm_up_that_ran_out_of_time_or_was_only_killed_fails(tmp_path):
    """#820: only a crash that Unreal itself reports is one."""
    late = ended(tmp_path, ['LogPython: [Warm] frame 0'], timeout_s=20)
    assert late.outcome.reason == 'timeout'
    with pytest.raises(JobFailure, match='timed out'):
        warnings_of(late, tmp_path)
    (tmp_path / 'render.1.log').unlink()
    killed = ended(tmp_path, [DONE], ['LogExit: Preparing to exit.'], exit_code=137)
    assert killed.outcome.reason == 'exited'
    with pytest.raises(JobFailure, match='exit code 137'):
        warnings_of(killed, tmp_path)


def test_a_good_warm_up_has_no_warning(tmp_path):
    """#820."""
    assert warnings_of(ended(tmp_path, [DONE], ['LogExit: Exiting.'], exit_code=0), tmp_path) == ()


@pytest.mark.parametrize('fresh', [True, False], ids=['its own result', 'only the result of an earlier warm-up'])
def test_the_job_goes_on_and_the_warm_up_is_remembered(tmp_path, fresh):
    """#820: and nothing of an earlier warm-up speaks for the one that crashed."""
    flow, runner = ue_flow(tmp_path)
    prep = flow.prep()
    flow.job.warmup_result.write_text('{"ok": true}', encoding='utf-8')

    def launch(*_args, **_kwargs):
        run = ended(tmp_path, [DONE], CRASH)
        if fresh:
            flow.job.warmup_result.write_text(json.dumps({'ok': True, 'quiet': True}), encoding='utf-8')
        return run
    runner.launch = launch
    if fresh:
        flow.warm_up(prep, 1)
        assert flow.summary.warnings() == (warmup_end.CRASHED,)
    else:
        with pytest.raises(JobFailure, match='critical_error'):
            flow.warm_up(prep, 1)
    assert (tmp_path / 'marker.json').is_file() is fresh
