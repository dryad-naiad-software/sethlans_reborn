# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What Unreal 5.8.4 writes when the card is lost or full on Vulkan (#778).

``VerifyVulkanResult`` (``VulkanUtil.cpp``) splits its message over three lines: the category and the number are on
the first, the name of the error on the third. After a lost device Unreal leaves without a critical error. Running
out of the card's memory (``VulkanMemory.cpp``) is a fatal error whose text is on the line after ``Fatal error:``.
"""
import pytest

from sethlans_worker_agent.unreal_executor import log_validation as lv
from sethlans_worker_agent.unreal_executor import render_check
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, JobFailure, LocalConflict

from ._process_runner_world import World
from .test_pilot_flow_failure import LINE, failing_flow, launch
from .test_pilot_others import with_others

STAMP = '[2026.12.28-10.00.00:000][128]'
CALL = STAMP + 'LogVulkanRHI: Error: Device->GetFence(Queue, *Payload) failed, VkResult={}'


def _call(number, name):
    return [CALL.format(number), ' at ./Runtime/VulkanRHI/Private/VulkanSubmission.cpp:100 ', f' with error {name}']


def _fatal(text):
    return [STAMP + 'LogCore: Error: appError called: Fatal error: [File:./Runtime/VulkanRHI/Private/VulkanMemory.cpp]'
            ' [Line: 3114] ', text, '']


FULL = [
    pytest.param(_fatal('Out Of Memory, trying to allocate 134217728 bytes'), id='buffer or image'),
    pytest.param(_fatal('Out of Local Memory, Requested65536.00KB MemTypeIndex=1'), id='device allocation'),
    pytest.param(_call(-2, 'VK_ERROR_OUT_OF_DEVICE_MEMORY'), id='call'),
]
NOT_FULL = [
    pytest.param(_fatal('Out of Host Memory, Requested65536.00KB MemTypeIndex=1'), id='main memory'),
    pytest.param(_call(-1, 'VK_ERROR_OUT_OF_HOST_MEMORY'), id='call, main memory'),
    # Unreal goes on after both: it takes another kind of memory.
    pytest.param([STAMP + 'LogVulkanRHI: Warning: Failed to allocate Device Memory, Requested=65536.00Kb MemTypeIndex=1',
                  STAMP + 'LogVulkanRHI: Warning: Out of memory on Vulkan; MemoryTypeIndex=1, AllocSize=64.000MB'],
                 id='only warnings'),
]


def test_a_lost_device_on_vulkan_is_a_gpu_loss():
    """#778: it was told as a plain exit code 1, because the error's name is not on the line of the category."""
    lines = _call(-4, 'VK_ERROR_DEVICE_LOST') + [
        STAMP + 'LogCore: FUnixPlatformMisc::RequestExit(1, FVulkanDynamicRHI.TerminateOnGPUCrash)']
    scan = lv.scan_lines(lines)
    assert (scan.fatal_hits(), scan.count('gpu_device_lost'), scan.count('exit_status_zero')) == (['gpu_device_lost'], 1, 0)
    assert lv.scan_lines(_call(-40, 'other')).fatal_hits() == []


def test_a_warm_up_that_lost_the_card_says_so(tmp_path):
    """#778: Unreal wrote the error and its report and was gone before the worker looked again; seen on a real card."""
    world = World(tmp_path)

    def lose_the_card():
        world.log(*_call(-4, 'VK_ERROR_DEVICE_LOST'), STAMP + 'LogVulkanRHI: Error: ', 'DEVICE FAULT REPORT:', '',
                  STAMP + 'LogCore: FUnixPlatformMisc::RequestExit(1, FVulkanDynamicRHI.TerminateOnGPUCrash)')
        world.root.alive = False

    world.steps[2] = lose_the_card
    outcome = world.run(world.spec(phase='warmup', fatal_rules=lv.fatal_rules()))
    with pytest.raises(JobFailure) as info:
        render_check.check_warmup(outcome)
    assert str(info.value).startswith('Unreal warm-up hit a fatal log line (gpu_device_lost): ')
    assert info.value.kind == MACHINE  # a render's next try goes to another machine


def _run_with(tmp_path, lines, max_used=9000):
    run = launch(tmp_path, 'render', max_used)
    with open(run.log_path, 'a', encoding='utf-8') as log:
        log.write('\r\n'.join(lines) + '\r\n')
    return run


@pytest.mark.parametrize('lines', FULL)
def test_a_pilot_that_ran_out_of_the_cards_memory_between_two_samples_does_not_fit(tmp_path, lines):
    """#778: Linux moves nothing out of a full card: Unreal ends, often before a sample saw the card full."""
    flow = failing_flow(tmp_path, [launch(tmp_path, 'warmup', 8000), _run_with(tmp_path, lines)])
    metrics = flow.run().metrics
    assert (metrics.verdict, metrics.lower_bound_mb, metrics.peak_mb) == ('does_not_fit', 8700, 8700)


@pytest.mark.parametrize('lines', NOT_FULL)
def test_a_failure_for_another_reason_stands(tmp_path, lines):
    """#778: main memory that ran out, or a failed try Unreal went on from, says nothing about the card's size."""
    flow = failing_flow(tmp_path, [_run_with(tmp_path, lines)])
    with pytest.raises(JobFailure) as info:
        flow.run()
    assert info.value is flow.failure


def test_a_card_that_other_programs_filled_gives_no_verdict(tmp_path):
    """#778: as with a sample of a full card, their memory is not the pilot's."""
    run = with_others(_run_with(tmp_path, _fatal('Out Of Memory, trying to allocate 134217728 bytes')), 900)
    assert max(run.outcome.vram.max_used.values()) < LINE
    with pytest.raises(LocalConflict):
        failing_flow(tmp_path, [run]).run()
