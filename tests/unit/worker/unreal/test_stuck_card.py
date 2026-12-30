# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A render on a card that stopped answering, from the running process to the worker page (#756 UL-HANG-1, UL-HANG-2)."""
import dataclasses
import json
import os
import re
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.cards import matching, unreal_cards, vulkan_state
from sethlans_worker_agent.cards import warnings as card_warnings
from sethlans_worker_agent.unreal_executor import (
    adapter_log, capabilities, card_fault, kernel_log, launch_env, not_offered, refused_projects,
    render_check, silence_watch)
from sethlans_worker_agent.unreal_executor.adapter_choice import Choice
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, Cancelled, CardStopped, SurvivorsLeft
from sethlans_worker_agent.utils.helper_process import HelperResult
from tests._unreal_system import LINUX, WINDOWS, pin_system
from tests._unreal_worker_state import enable_unreal, unreal_runtime_reset  # noqa: F401

from ._executor_fakes import outcome, params
from ._linux_cards import CARD, FIRST, GOOD_MAP, NAME, machine_inventory, section
from ._process_runner_world import World
from ._runner_fakes import ROOT_PID, make_launch
from .test_phases_and_recovery import runner

BOOT, STARTED, HANG = 'c' * 32, 100.0, 900.0
OURS = f'NVRM: Xid (PCI:0000:23:00): 109, pid={ROOT_PID}, name=UnrealEditor-Cmd, Ch 00000096, errorString CTX SWITCH TIMEOUT'
AMD = 'amdgpu 0000:23:00.0: amdgpu: GPU reset begin!'
STATFS = "[2026.01.02-03.04.05:678][ 12]LogCore: Warning: Unable to statfs('/x/Saved'): errno=2 (No such file or directory)"


class Machine:
    """A render that writes nothing and uses ``cpu_per_tick`` seconds of processor time, and the kernel log."""

    def __init__(self, tmp_path, monkeypatch, *messages, cpu_per_tick=2.0, on_look=None, system=LINUX):
        self.world, self.on_look, self.looks, self.log_lines = World(tmp_path), on_look, [], ()
        self.output = ''.join(json.dumps({'_BOOT_ID': BOOT, '_TRANSPORT': 'kernel', 'MESSAGE': message,
                                          '__MONOTONIC_TIMESTAMP': '150000000'}) + '\n' for message in messages).encode()
        self.cpu, self.on_tick = cpu_per_tick, {}
        self.world.steps = SimpleNamespace(get=self._step)
        monkeypatch.setattr(os, 'getsid', lambda pid: ROOT_PID, raising=False)
        monkeypatch.setattr(card_fault.process_mark, 'start_mark', lambda _pid: card_fault.process_mark.StartMark(1, BOOT))
        monkeypatch.setattr(kernel_log.shutil, 'which', lambda name, path: name)
        monkeypatch.setattr(kernel_log.helper_process, 'run', self._look)
        pin_system(monkeypatch, system)

    def _step(self, tick):
        self.world.root.cpu += self.cpu
        self.on_tick.get(tick, lambda: None)()
        if self.log_lines and tick % 30 == 0:
            self.world.log(*self.log_lines)

    def _look(self, args, timeout_s, stop_asked, **_kwargs):
        self.looks.append((args[0], self.world.clock.now, stop_asked()))
        if self.on_look is not None:
            self.on_look()
            assert stop_asked()
        return HelperResult(0, self.output)

    def render(self, tmp_path, **values):
        launch = make_launch(tmp_path, env=launch_env.build(str(tmp_path / 'ueprofile')))
        (tmp_path / 'output').mkdir()
        spec = self.world.spec(**{'launch': launch, 'hang_s': HANG, 'timeout_s': 3600, 'card_key': CARD,
                                  'first_output_dir': tmp_path / 'output', **values})
        return self.world.run(spec, windows=False, exit_wait_s=0)


@pytest.mark.parametrize('cpu_per_tick', [0.0, 2.0])
@pytest.mark.parametrize('phase', ['render', 'warmup'])
@pytest.mark.parametrize('message, report, ends', [
    (OURS, 'Xid 109', 60), (AMD, 'GPU reset', 120), (OURS.replace(f' pid={ROOT_PID},', ''), 'Xid 109', HANG)])
def test_a_silent_render_whose_card_stopped_is_ended(tmp_path, monkeypatch, message, report, ends, phase, cpu_per_tick):
    """#842, UL-HANG-2: after a minute, or when a second look a minute later says the same; busy or idle."""
    machine = Machine(tmp_path, monkeypatch, message, cpu_per_tick=cpu_per_tick)
    result = machine.render(tmp_path, phase=phase)
    assert (result.reason, result.card_report, result.wall_s) == ('hang', report, ends)
    assert machine.looks[0] == ('journalctl', STARTED + 60, False) and machine.world.root.killed
    assert f'for {int(ends)} s' in result.detail


def test_the_reason_names_the_silence_since_the_last_picture(tmp_path, monkeypatch):
    """#842: no log line was ever written, but a picture came 40 s after the start."""
    machine = Machine(tmp_path, monkeypatch, OURS)
    machine.on_tick = {20: lambda: (tmp_path / 'output' / 'frame.0001.png').write_bytes(b'x')}
    result = machine.render(tmp_path)
    assert result.reason == 'hang' and 100 <= result.wall_s <= 100 + 2 * silence_watch.CHECK_SECONDS
    assert result.detail == ("no log output or new picture for 60 s, and the system's log reports a graphics card fault "
                             "(Xid 109)")


def test_a_render_whose_work_is_done_is_not_looked_at_early(tmp_path, monkeypatch):
    """#842: it is silent while it closes, and a fault then must not turn a finished render into a failed one."""
    machine = Machine(tmp_path, monkeypatch, OURS)
    machine.on_tick = {2: lambda: machine.world.log('all done')}
    result = machine.render(tmp_path, success_marker=re.compile('all done'), quit_grace_s=200)
    assert (result.reason, result.card_report, machine.looks) == ('exited_after_grace', '', [])


@pytest.mark.parametrize('messages', [
    (), ('usb 1-2: new high-speed USB device',), (OURS.replace('0000:23', '0000:03'),),
    (OURS.replace(f'pid={ROOT_PID}', 'pid=77'),)], ids=['empty', 'nothing', 'another card', 'another program'])
def test_a_silent_busy_render_goes_on_when_the_log_says_nothing_about_it(tmp_path, monkeypatch, messages):
    """UL-HANG-2, #842: up to its usual time limit; the log is read four times early and once after the whole silence."""
    machine = Machine(tmp_path, monkeypatch, *messages)
    result = machine.render(tmp_path)
    assert (result.reason, result.card_report, len(machine.looks)) == ('timeout', '', 5) and result.wall_s >= 3600


@pytest.mark.parametrize('messages, report', [((), ''), ((OURS.replace(f' pid={ROOT_PID},', ''),), 'Xid 109')])
def test_an_idle_render_ends_with_or_without_the_log(tmp_path, monkeypatch, messages, report):
    """UL-HANG-1: although it repeats the line about its disk; the log only words the reason."""
    machine = Machine(tmp_path, monkeypatch, *messages, cpu_per_tick=0.0)
    machine.log_lines = (STATFS,)
    result = machine.render(tmp_path)
    assert (result.reason, result.card_report, result.wall_s) == ('hang', report, HANG)
    assert 'no log output for 900 s' in result.detail


@pytest.mark.parametrize('cause', ['shutdown', 'canceled'])
def test_a_stop_during_the_look_wins(tmp_path, monkeypatch, cause):
    """#756: a job stopped by a person or a shutdown is no failed try; what the driver said is still kept."""
    stops = []
    machine = Machine(tmp_path, monkeypatch, OURS, on_look=lambda: stops.append(cause))
    result = machine.render(tmp_path, cancel=lambda: stops[0] if stops else None)
    assert (result.reason, result.card_report) == (cause, 'Xid 109')


@pytest.mark.parametrize('system, card_key', [(WINDOWS, CARD), (LINUX, None)])
def test_no_log_is_read_where_none_can_help(tmp_path, monkeypatch, system, card_key):
    """UL-WIN-1: on Windows, and for a start without a card, the time limit alone ends a busy render."""
    machine = Machine(tmp_path, monkeypatch, OURS, system=system)
    result = machine.render(tmp_path, card_key=card_key)
    assert (result.reason, result.card_report, machine.looks) == ('timeout', '', [])


class TestTheCard:
    CHOICE = Choice(42, CARD, NAME, 2, 0x1002, 0x744C, 0xCC)

    @pytest.fixture(autouse=True)
    def _machine(self, monkeypatch, unreal_runtime_reset):  # noqa: F811 - the fixture
        enable_unreal(monkeypatch)
        unreal_cards.reset_for_tests()
        vulkan_state.note(GOOD_MAP, 0.0)
        monkeypatch.setattr(unreal_cards, 'current_usable',
                            lambda cached_only=False: unreal_cards.usable(section(), machine_inventory()))
        yield
        unreal_cards.reset_for_tests()
        adapter_log.reset_for_tests()

    @staticmethod
    def launch(**values):
        report = values.pop('card_report', 'Xid 109')
        r, calls = runner(dataclasses.replace(outcome(exit_code=None, **values), card_report=report, adapter_chosen=2))
        r.project = refused_projects.project_key(params())
        return calls, lambda phase='render': r.launch(phase, 1, SimpleNamespace(env={}), adapter=TestTheCard.CHOICE)

    @staticmethod
    def assert_out():
        inventory = machine_inventory()
        assert [card.key for card in unreal_cards.evaluate(section(), inventory)[0]] == [FIRST]
        assert capabilities.snapshot()['stopped_cards'] == [CARD]
        [warning] = card_warnings.unreal_card_warnings(matching.evaluate(section(), inventory))
        assert warning['key'] == CARD and vulkan_state.STOPPED.format(fault='Xid 109') in warning['text']
        assert 'its project hung on this worker because the graphics card' in refused_projects.refusal(params())  # #783

    def test_it_is_out_until_the_worker_restarts_and_the_job_fails_as_usual(self):
        """UL-HANG-2, UL-MGR-3: claims, worker page and heartbeat; the job is one failed try with the driver's words."""
        calls, launch = self.launch(reason='hang')
        run = launch()
        assert calls['specs'][0].card_key == CARD
        with pytest.raises(CardStopped) as failed:
            render_check.check_render(run.outcome, 'render.1.log', 1, 10)
        assert failed.value.kind == MACHINE and failed.value.message == (
            "Unreal render hung. The graphics card stopped answering (driver report: Xid 109).")
        with pytest.raises(CardStopped, match='^Unreal warm-up hung. The graphics card'):
            render_check.check_warmup(run.outcome)
        self.assert_out()
        vulkan_state.note(GOOD_MAP, 1.0)
        vulkan_state.proven(CARD)
        self.assert_out()

    @pytest.mark.parametrize('values, raised', [
        ({'reason': 'hang', 'survivors': ((7, 'UnrealEditor-Cmd'),)}, SurvivorsLeft), ({'reason': 'shutdown'}, Cancelled)])
    def test_it_is_out_before_the_job_ends_another_way(self, values, raised):
        """UL-HANG-2: a program that hangs in the driver, or a job that was just stopped."""
        _calls, launch = self.launch(**values)
        with pytest.raises(raised):
            launch()
        self.assert_out()

    def test_an_ordinary_hang_leaves_the_card(self):
        """UL-HANG-1: without a driver report the project may be the reason."""
        _calls, launch = self.launch(reason='hang', detail='no log output for 900 s', card_report='')
        run = launch()
        with pytest.raises(render_check.JobFailure, match=r'^Unreal render hung \(no log output') as failed:
            render_check.check_render(run.outcome, 'render.1.log', 1, 10)
        assert not isinstance(failed.value, CardStopped)
        assert not vulkan_state.why_not(CARD) and not_offered.add_to({'disabled_reason': ''})['stopped_cards'] == []
        assert refused_projects.refusal(params()) == ''
