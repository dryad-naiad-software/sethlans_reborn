# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A start of Unreal on Linux whose graphics card is lost, for the ``test_card_fault_*`` modules (#783). The driver's and
Unreal's lines are those of a real start. Import ``cards_in_use`` for a machine whose cards are all offered.
"""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.unreal_executor import (
    card_fault, kernel_log, launch_env, not_offered, phases, render_check, runtime)
from sethlans_worker_agent.unreal_executor.adapter_choice import Choice
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from sethlans_worker_agent.unreal_executor.prelaunch import PreLaunch
from sethlans_worker_agent.unreal_executor.runner_types import MB
from sethlans_worker_agent.unreal_executor.zen_log import ZenLogResult
from tests._unreal_system import LINUX, pin_system

from ._executor_fakes import trace
from ._linux_cards import CARD, GOOD_MAP, NAME
from ._process_runner_world import World
from ._runner_fakes import ROOT_PID, FakeProcess, TickEvent, make_launch

BOOT, STARTED = 'c' * 32, 100.0
XID = (f'NVRM: Xid (PCI:0000:23:00): 109, pid={ROOT_PID}, name=UnrealEditor-Cm, channel 0x00000004, '
       'errorString CTX SWITCH TIMEOUT, Info 0x1c003')
MMU = (f'NVRM: Xid (PCI:0000:23:00): 31, pid={ROOT_PID}, name=UnrealEditor-Cm, intr 00000000. MMU Fault: ENGINE GRAPHICS '
       'GPC0 UNRECOGNIZED_CLIENT faulted @ 0x8124e_0000edb0. Fault is of type UNRECOGNIZED_FAULT UNRECOGNIZED_ACCESS_TYPE')
NO_PID = 'NVRM: Xid (PCI:0000:23:00): 109, errorString CTX SWITCH TIMEOUT, Info 0x1'
AMD = 'amdgpu 0000:23:00.0: amdgpu: '
RING, BEGIN, CURED = (AMD + text for text in (
    'ring gfx_0.0.0 timeout, signaled seq=11394, emitted seq=11396', 'GPU reset begin!', 'GPU reset(1) succeeded!'))
STAMP = '[2026.01.02-03.04.05:678][716]LogVulkanRHI: Error: '
LOST = (STAMP + 'VulkanRHI::vkQueueSubmit(Queue, InSubmitInfos.Num(), InSubmitInfos.GetData(), FenceHandle) failed, '
        'VkResult=-4', ' at ./Runtime/VulkanRHI/Private/VulkanQueue.cpp:491 ', ' with error VK_ERROR_DEVICE_LOST')
REASON = 'Unreal warm-up ended early. The graphics card stopped answering (driver report: {}).'


class Machine:
    """A warm-up on ``CARD`` that writes ``lines`` in its third second and is gone, and the kernel log (``None``: no
    right to read it)."""

    def __init__(self, tmp_path, monkeypatch, *messages, lines=(), exit_code=1, at=101.0, system=LINUX, readable=True):
        self.world = World(tmp_path)
        self.tmp_path, self.lines, self.looks = tmp_path, lines, []
        self.entries = [kernel_log.Entry(BOOT, int(at * 1_000_000), message) for message in messages] if readable else None
        self.process = FakeProcess(self.world.root)
        self.process.exit_code = exit_code
        self.world.popen = lambda _args, **_kwargs: self.process
        self.world.steps = {3: self.end}
        self.cause = self.used = self.runner = None
        self.on_look = lambda: None
        monkeypatch.setattr('os.getsid', lambda pid: ROOT_PID, raising=False)
        monkeypatch.setattr(card_fault.process_mark, 'start_mark', lambda _pid: card_fault.process_mark.StartMark(1, BOOT))
        monkeypatch.setattr(card_fault.FaultReader.__init__, '__defaults__', (self._read, lambda: BOOT))
        pin_system(monkeypatch, system)

    def end(self):
        self.world.log(*self.lines)
        self.world.root.alive = False

    def _run(self, spec, _registry):
        result = self.world.run(spec, windows=False, exit_wait_s=0)
        if self.used is not None:
            result.vram = trace({1: self.used}, total=24560)
        return result

    def _read(self, command, _env, _stop_asked, **_kwargs):
        self.looks.append((command[0], self.world.root.alive))
        self.on_look()
        return self.entries

    def start(self, adapter=Choice(42, CARD, NAME, 2, 0x1002, 0x744C, 0xCC), phase='warmup', timeout_s=3600,
              project='', asset_id=None, project_id=''):
        config = phases.PhaseConfig(
            cache_dir='c', zen_port=8668, worker_sid=None, merged_names=[], timeouts={phase: timeout_s}, hang_s=900,
            quit_grace_s=60, log_max_bytes=512 * MB, log_flood_bytes_per_min=100 * MB)
        folder = self.tmp_path
        job = SimpleNamespace(log=lambda *_: folder / 'render.1.log', stdout=lambda *_: folder / 'out.txt',
                              ledger=folder / 'procs.json', output=folder)
        runner = phases.PhaseRunner(
            config=config, registry=None, job_dir=job, cancel=lambda: self.cause, sampler=None,
            shutdown_event=TickEvent(self.world.clock, self.world.scenario),
            run=self._run, project=project, asset_id=asset_id, project_id=project_id,
            prelaunch=lambda *_args, **_kwargs: PreLaunch(ok=True), loopback_factory=lambda *_args, **_kwargs: lambda: None,
            verify_zen=lambda *_args, **_kwargs: ZenLogResult(ok=True, detail=''))
        started = make_launch(folder, env=launch_env.build(str(folder / 'ueprofile')))
        self.runner = runner
        return runner.launch(phase, 1, started, adapter=adapter).outcome

    def failure(self, **values):
        with pytest.raises(JobFailure) as failed:
            render_check.check_warmup(self.start(**values))
        return failed.value


@pytest.fixture
def cards_in_use():
    runtime.reset_for_tests()
    vulkan_state.reset_for_tests()
    not_offered.reset_for_tests()
    vulkan_state.note(GOOD_MAP, 0.0)
    yield
    runtime.reset_for_tests()
    vulkan_state.reset_for_tests()
    not_offered.reset_for_tests()


def is_out(key=CARD) -> bool:
    return bool(vulkan_state.why_not(key)) and key in not_offered.add_to({'disabled_reason': ''})['stopped_cards']
