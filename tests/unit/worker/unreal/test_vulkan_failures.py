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
from sethlans_worker_agent.unreal_executor import render_check, vulkan_memory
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


def _heaps(primary=' - PrimaryHeap'):
    """What Unreal writes when it opens a card with a small second heap (no resizable BAR) beside its own memory."""
    display = STAMP + 'LogVulkanRHI: Display: '
    return [display + line for line in (
        '3 Device Memory Heaps:',
        '  0: Flags 0x1 - Size 17094934528 (16303.00 MB) - Used 0 (0.00%) - DeviceLocal' + primary,
        '  1: Flags 0x0 - Size 74078588928 (70646.84 MB) - Used 0 (0.00%)',
        '  2: Flags 0x1 - Size 224395264 (214.00 MB) - Used 0 (0.00%) - DeviceLocal',
        '4 Device Memory Types (Not unified):',
        '  1: Flags 0x00001 - Heap  0 - VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT',
        '  0: Flags 0x00000 - Heap  1 - ',
        '  3: Flags 0x0000e - Heap  1 - VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT',
        '  4: Flags 0x00007 - Heap  2 - VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT|VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT')]


def _failed_in(*types):
    return [f'{STAMP}LogVulkanRHI: Warning: Failed to allocate Device Memory, Requested=65536.00Kb MemTypeIndex={number}'
            for number in types]


ON_CARD, IN_MAIN, IN_SECOND_HEAP = 1, 3, 4
RAN_OUT = ['Out Of Memory, trying to allocate 134217728 bytes', 'Out of Local Memory, Requested65536.00KB MemTypeIndex=3',
           'Out of Host Memory, Requested65536.00KB MemTypeIndex=3', 'Out of ? Memory, Requested0.00KB MemTypeIndex=0']
CARD_FULL = _heaps() + _failed_in(ON_CARD, IN_MAIN) + _fatal(RAN_OUT[0])
FULL = [pytest.param(_heaps() + _failed_in(ON_CARD, IN_MAIN) + _fatal(text), id=text[:13]) for text in RAN_OUT] + [
    pytest.param(_call(-2, 'VK_ERROR_OUT_OF_DEVICE_MEMORY'), id='call')]
NOT_FULL = [
    *(pytest.param(_heaps() + _failed_in(IN_MAIN, 0) + _fatal(text), id=f'main memory, {text[:13]}') for text in RAN_OUT),
    pytest.param(_heaps() + _failed_in(IN_SECOND_HEAP) + _fatal(RAN_OUT[0]), id='second heap of the card'),
    pytest.param(_heaps() + _fatal(RAN_OUT[1]), id='no warning'),
    pytest.param(_failed_in(ON_CARD) + _fatal(RAN_OUT[0]), id='no list'),
    pytest.param(_heaps(primary='') + _failed_in(ON_CARD) + _fatal(RAN_OUT[0]), id='no primary heap'),
    pytest.param(_heaps() + _failed_in(ON_CARD) + _fatal('Assertion failed: Index >= 0'), id='went on in main memory'),
    pytest.param(_call(-1, 'VK_ERROR_OUT_OF_HOST_MEMORY'), id='call, main memory'),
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
    """#778: Unreal ends when neither the card nor main memory has a place, often before a sample saw the card full."""
    flow = failing_flow(tmp_path, [launch(tmp_path, 'warmup', 8000), _run_with(tmp_path, lines)])
    metrics = flow.run().metrics
    assert (metrics.verdict, metrics.lower_bound_mb, metrics.peak_mb) == ('does_not_fit', 8700, 8700)


@pytest.mark.parametrize('lines', NOT_FULL)
def test_a_failure_for_another_reason_stands(tmp_path, lines):
    """#778: only the card's own memory counts: these texts are also written when main memory ran out."""
    flow = failing_flow(tmp_path, [_run_with(tmp_path, lines)])
    with pytest.raises(JobFailure) as info:
        flow.run()
    assert info.value is flow.failure


def test_a_card_that_other_programs_filled_gives_no_verdict(tmp_path):
    """#778: as with a sample of a full card, their memory is not the pilot's."""
    run = with_others(_run_with(tmp_path, CARD_FULL), 900)
    assert max(run.outcome.vram.max_used.values()) < LINE
    with pytest.raises(LocalConflict):
        failing_flow(tmp_path, [run]).run()


@pytest.mark.parametrize('limit_mb', [0, 512])
def test_a_log_over_the_size_limit_or_gone_is_no_proof(tmp_path, monkeypatch, limit_mb):
    """#778: the limit of the other log checks holds here too."""
    log = tmp_path / 'render.log'
    assert vulkan_memory.log_says_full(log) is False
    log.write_text('\n'.join(CARD_FULL) + '\n', encoding='utf-8')
    monkeypatch.setattr(vulkan_memory.config_unreal, 'LOG_MAX_MB', limit_mb)
    assert vulkan_memory.log_says_full(log) is (limit_mb > 0)
