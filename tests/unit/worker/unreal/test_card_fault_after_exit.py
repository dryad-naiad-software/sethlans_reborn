# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A graphics card fault behind an Unreal start that ended by itself on Linux (#783): the one look into the kernel
log after the end, the reason a person reads, and what it means for the card. The driver's and Unreal's lines are
those of a real start whose card was lost.
"""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.unreal_executor import card_fault, kernel_log, launch_env, not_offered, phases, render_check
from sethlans_worker_agent.unreal_executor.adapter_choice import Choice
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, Cancelled, CardStopped, JobFailure
from sethlans_worker_agent.unreal_executor.prelaunch import PreLaunch
from sethlans_worker_agent.unreal_executor.runner_types import MB
from sethlans_worker_agent.unreal_executor.zen_log import ZenLogResult
from tests._unreal_system import LINUX, WINDOWS, pin_system
from tests._unreal_worker_state import unreal_runtime_reset  # noqa: F401 - the fixture

from ._executor_fakes import outcome, trace
from ._job_run_world import World as JobWorld
from ._job_run_world import pilot_flow, png_flow
from ._linux_cards import CARD, FIRST, GOOD_MAP, NAME
from ._process_runner_world import World
from ._runner_fakes import ROOT_PID, FakeProcess, FakePs, TickEvent, make_launch
from .test_pilot_flow_failure import LINE, failing_flow, launch
from .test_vulkan_failures import CARD_FULL

BOOT, STARTED = 'c' * 32, 100.0
KID = 1001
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
        self.cause = self.used = None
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

    def _read(self, command, _env, _stop_asked):
        self.looks.append((command[0], self.world.root.alive))
        self.on_look()
        return self.entries

    def start(self, adapter=Choice(42, CARD, NAME, 2, 0x1002, 0x744C, 0xCC), phase='warmup', timeout_s=3600):
        config = phases.PhaseConfig(
            cache_dir='c', zen_port=8668, worker_sid=None, merged_names=[], timeouts={phase: timeout_s}, hang_s=900,
            quit_grace_s=60, log_max_bytes=512 * MB, log_flood_bytes_per_min=100 * MB)
        folder = self.tmp_path
        job = SimpleNamespace(log=lambda *_: folder / 'render.1.log', stdout=lambda *_: folder / 'out.txt',
                              ledger=folder / 'procs.json', output=folder)
        runner = phases.PhaseRunner(
            config=config, registry=None, job_dir=job, cancel=lambda: self.cause, sampler=None,
            shutdown_event=TickEvent(self.world.clock, self.world.scenario),
            run=self._run,
            prelaunch=lambda *_args, **_kwargs: PreLaunch(ok=True), loopback_factory=lambda *_args, **_kwargs: lambda: None,
            verify_zen=lambda *_args, **_kwargs: ZenLogResult(ok=True, detail=''))
        started = make_launch(folder, env=launch_env.build(str(folder / 'ueprofile')))
        return runner.launch(phase, 1, started, adapter=adapter).outcome

    def failure(self, **values):
        with pytest.raises(JobFailure) as failed:
            render_check.check_warmup(self.start(**values))
        return failed.value


@pytest.fixture(autouse=True)
def _cards(unreal_runtime_reset):  # noqa: F811 - the fixture
    vulkan_state.reset_for_tests()
    not_offered.reset_for_tests()
    vulkan_state.note(GOOD_MAP, 0.0)
    yield
    vulkan_state.reset_for_tests()
    not_offered.reset_for_tests()


def is_out(key=CARD) -> bool:
    return bool(vulkan_state.why_not(key)) and key in not_offered.add_to({'disabled_reason': ''})['stopped_cards']


@pytest.mark.parametrize('messages, lines, fault', [
    ((XID, MMU), LOST, 'Xid 109'),
    ((XID,), (), 'Xid 109'),            # Unreal had no time to write why it ended
    ((MMU,), LOST, 'Xid 31'),
    ((NO_PID,), LOST, 'Xid 109'),       # newer drivers leave the PID out
    ((RING, BEGIN), LOST, 'GPU reset'),
    ((RING, BEGIN, CURED), LOST, 'GPU reset'),  # the card is back, the program it was taken from is not
    ((RING,), LOST, 'ring timeout'),
])
def test_a_start_whose_card_was_lost_says_so_and_the_card_stays(tmp_path, monkeypatch, messages, lines, fault):
    """#783: one look, after the processes are gone; the failure is one of the machine, the card is offered on."""
    machine = Machine(tmp_path, monkeypatch, *messages, lines=lines)
    failure = machine.failure()
    assert isinstance(failure, CardStopped)
    assert (failure.message, failure.kind) == (REASON.format(fault), MACHINE)
    assert machine.looks == [('journalctl', False)] and not is_out()


@pytest.mark.parametrize('messages, lines, at', [
    ((), LOST, 101.0),
    ((MMU,), (), 101.0),                # not one that ends a program by itself
    ((NO_PID,), (), 101.0),             # may be another program's
    ((RING, BEGIN), (), 101.0),         # the same
    ((XID.replace(f'pid={ROOT_PID}', 'pid=77'),), LOST, 101.0),
    ((XID.replace('0000:23', '0000:03'),), LOST, 101.0),
    ((XID, BEGIN), LOST, STARTED - 1),
], ids=['nothing', 'Xid 31 alone', 'no PID alone', 'AMD alone', 'another program', 'another card', 'before the start'])
def test_a_failure_the_log_does_not_explain_is_an_ordinary_one(tmp_path, monkeypatch, messages, lines, at):
    """#783: a fault counts for this start only when it names it, or when Unreal says that it lost the card too."""
    for _ in range(2):
        folder = tmp_path / str(_)
        folder.mkdir()
        machine = Machine(folder, monkeypatch, *messages, lines=lines, at=at)
        assert not isinstance(machine.failure(), CardStopped) and len(machine.looks) == 1
    assert not is_out()


def test_a_fault_of_a_process_that_ended_earlier_is_this_start_s_too(tmp_path, monkeypatch):
    """#783: every process the start ever had counts, not only those of its last second."""
    machine = Machine(tmp_path, monkeypatch, XID.replace(f'pid={ROOT_PID}', f'pid={KID}'))
    kid = machine.world.procs[KID] = FakePs(KID)
    machine.world.root.kids = [kid]
    machine.world.steps[2] = lambda: setattr(kid, 'alive', False)
    assert isinstance(machine.failure(), CardStopped)


def test_a_render_and_a_time_limit_say_it_as_well(tmp_path, monkeypatch):
    """#783: every failed end is looked at, not only a warm-up's."""
    result = Machine(tmp_path, monkeypatch, XID).start(phase='render')
    with pytest.raises(CardStopped, match=r'^Unreal render ended early\. The graphics card stopped answering'):
        render_check.check_render(result, tmp_path / 'render.1.log', 1)
    machine = Machine(tmp_path, monkeypatch, XID)
    machine.world.steps = {}
    assert machine.failure(timeout_s=5).message.startswith('Unreal warm-up timed out. The graphics card stopped answering')


def test_a_log_nobody_may_read_leaves_unreal_s_own_word(tmp_path, monkeypatch):
    """#783: many accounts have no right to the kernel log. Then a lost device alone is the fault, no other end is."""
    machine = Machine(tmp_path, monkeypatch, lines=LOST, readable=False)
    assert machine.failure().message == REASON.format('device lost')
    other = tmp_path / 'other'
    other.mkdir()
    assert not isinstance(Machine(other, monkeypatch, readable=False).failure(), CardStopped)
    assert not is_out()


@pytest.mark.parametrize('values, start', [
    ({'system': WINDOWS}, {}), ({'exit_code': 0}, {}), ({}, {'adapter': None})], ids=['Windows', 'good end', 'no card'])
def test_no_look_where_it_says_nothing(tmp_path, monkeypatch, values, start):
    """#783: Windows stays as it is; a start that ended well or opened no card has no card to blame."""
    machine = Machine(tmp_path, monkeypatch, XID, lines=() if values.get('exit_code') == 0 else LOST, **values)
    assert machine.start(**start).card_report == '' and machine.looks == [] and not is_out()


def test_no_look_after_a_stop(tmp_path, monkeypatch):
    """#783: a job a person or a shutdown ended did not fail."""
    machine = Machine(tmp_path, monkeypatch, XID)
    machine.world.steps = {2: lambda: setattr(machine, 'cause', 'canceled')}
    with pytest.raises(Cancelled):
        machine.start()
    assert machine.looks == [] and not is_out()


def test_a_look_cut_short_by_a_stop_counts_nothing(tmp_path, monkeypatch):
    """#783: the log was not read to its end, which is not the same as a log nobody may read."""
    machine = Machine(tmp_path, monkeypatch, lines=LOST, readable=False)
    machine.on_look = lambda: setattr(machine, 'cause', 'canceled')
    assert machine.start().card_report == '' and len(machine.looks) == 1


class TestTheCount:

    @staticmethod
    def good_job(tmp_path, monkeypatch, flow, kind='render', key=CARD, **last):
        folder = tmp_path / f'job{len(list(tmp_path.iterdir()))}'
        folder.mkdir()
        world = JobWorld(folder, monkeypatch, kind=kind)
        pin_system(monkeypatch, WINDOWS)  # the job has no real project to check; its start carries the card itself

        def run(job):
            world.runner.runs.append(SimpleNamespace(
                phase='render', outcome=outcome(**last), pre=None, post=None, log_path=tmp_path / 'none.log', zen_ok=True,
                card_watch=SimpleNamespace(key=key, proven=True, log=SimpleNamespace(proven=True),
                                           memory=SimpleNamespace(verdict=lambda: 'right'))))
            return flow(job)
        world.flow_action = run
        assert world.run().success

    @staticmethod
    def fault(tmp_path, monkeypatch):
        folder = tmp_path / f'start{len(list(tmp_path.iterdir()))}'
        folder.mkdir()
        assert isinstance(Machine(folder, monkeypatch, XID, lines=LOST).failure(), CardStopped)

    def test_the_second_fault_takes_the_card_out(self, tmp_path, monkeypatch):
        """#783: no Unreal work on it until the worker restarts, with the page's text for such a card."""
        self.fault(tmp_path, monkeypatch)
        assert not is_out()
        self.fault(tmp_path, monkeypatch)
        assert is_out() and not is_out(FIRST)
        assert vulkan_state.why_not(CARD) == vulkan_state.STOPPED.format(fault='Xid 109')

    @pytest.mark.parametrize('job, stays', [
        ({'flow': png_flow}, True),
        ({'flow': pilot_flow, 'kind': 'pilot'}, True),
        ({'flow': pilot_flow, 'kind': 'pilot', 'exit_code': 1}, False),  # "does not fit": its last start failed
        ({'flow': png_flow, 'key': FIRST}, False),                       # on the other card
    ], ids=['render', 'pilot', 'pilot that failed', 'another card'])
    def test_a_good_job_on_the_card_in_between_starts_the_count_again(self, tmp_path, monkeypatch, job, stays):
        """#783: only a job that ended well on this card shows that it recovered."""
        self.fault(tmp_path, monkeypatch)
        self.good_job(tmp_path, monkeypatch, **job)
        self.fault(tmp_path, monkeypatch)
        assert is_out() is not stays


class TestThePilot:
    """#783: a card fault says nothing about the memory; a card that was full does."""

    @staticmethod
    def flow(tmp_path, machine, max_used):
        folder = tmp_path / 'measured'
        folder.mkdir()
        run = launch(folder, 'render', max_used)
        result = machine.start(phase='render')
        run.outcome.card_report = result.card_report
        with open(run.log_path, 'a', encoding='utf-8') as log:
            log.write('\n'.join(machine.lines) + '\n')
        try:
            render_check.check_render(result, tmp_path / 'render.1.log', 1)
        except JobFailure as failure:
            return failing_flow(tmp_path, [run], failure=failure)
        raise AssertionError('the start did not fail')

    def test_a_driver_fault_gives_no_verdict_even_on_a_full_card(self, tmp_path, monkeypatch):
        flow = self.flow(tmp_path, Machine(tmp_path, monkeypatch, XID, lines=LOST), LINE)
        with pytest.raises(CardStopped):
            flow.run()

    def test_a_card_whose_memory_ran_out_does_not_fit_whatever_the_driver_says(self, tmp_path, monkeypatch):
        """Unreal's own reason comes first; the driver may report the end of its last work as a fault."""
        machine = Machine(tmp_path, monkeypatch, XID, lines=CARD_FULL)
        assert self.flow(tmp_path, machine, 9000).run().metrics.verdict == 'does_not_fit'
        assert machine.looks == []

    def test_a_lost_device_without_a_driver_fault_on_a_full_card_does_not_fit(self, tmp_path, monkeypatch):
        flow = self.flow(tmp_path, Machine(tmp_path, monkeypatch, lines=LOST), LINE)
        assert flow.run().metrics.verdict == 'does_not_fit'


def test_a_full_card_and_a_log_nobody_may_read_leave_the_memory_verdict(tmp_path, monkeypatch):
    """#783: Unreal's word alone cannot tell a full card from a broken one, so the full card decides."""
    machine = Machine(tmp_path, monkeypatch, lines=LOST, readable=False)
    machine.used = LINE
    failure = machine.failure()
    assert not isinstance(failure, CardStopped) and 'gpu_device_lost' in failure.message
