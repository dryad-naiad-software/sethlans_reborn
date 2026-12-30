# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A graphics card fault behind an Unreal start that ended by itself on Linux (#783): the one look into the kernel
log after the end, the reason a person reads and the memory verdict (``test_card_fault_count``: what follows for the card).
"""
import pytest

from sethlans_worker_agent.unreal_executor import render_check
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, Cancelled, CardStopped, JobFailure
from tests._unreal_system import WINDOWS

from ._card_fault_world import (  # noqa: F401 - the fixture
    BEGIN, CURED, LOST, MMU, NO_PID, REASON, RING, STARTED, XID, Machine, cards_in_use, is_out)
from ._runner_fakes import ROOT_PID, FakePs
from .test_pilot_flow_failure import LINE, failing_flow, launch
from .test_vulkan_failures import CARD_FULL

KID = 1001
CLEAN_UP = f'NVRM: Xid (PCI:0000:23:00): 45, pid={ROOT_PID}, name=UnrealEditor-Cm, Ch 00000004'
RESET_FAILED = BEGIN.replace('GPU reset begin!', 'GPU reset(1) failed')
pytestmark = pytest.mark.usefixtures('cards_in_use')


@pytest.mark.parametrize('messages, lines, fault', [
    ((XID, MMU), LOST, 'Xid 109'),
    ((XID,), (), 'Xid 109'),            # Unreal had no time to write why it ended
    ((MMU,), LOST, 'Xid 31'),
    ((NO_PID,), LOST, 'Xid 109'),       # newer drivers leave the PID out
    ((RING, BEGIN), LOST, 'GPU reset'),
    ((RING, BEGIN, CURED), LOST, 'GPU reset'),  # the card is back, the program it was taken from is not
    ((RING, BEGIN, RESET_FAILED), LOST, 'GPU reset failed'),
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
    assert machine.failure().message == REASON.format('could not be read; Unreal reports a lost device')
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

    @pytest.mark.parametrize('messages', [(), (CLEAN_UP,)], ids=['nothing', 'only the clean-up'])
    def test_a_lost_device_without_a_driver_fault_on_a_full_card_does_not_fit(self, tmp_path, monkeypatch, messages):
        """The driver reports the clean-up after a program that was ended (Xid 45), also after our own kill."""
        flow = self.flow(tmp_path, Machine(tmp_path, monkeypatch, *messages, lines=LOST), LINE)
        assert flow.run().metrics.verdict == 'does_not_fit'


def test_a_full_card_and_a_log_nobody_may_read_leave_the_memory_verdict(tmp_path, monkeypatch):
    """#783: Unreal's word alone cannot tell a full card from a broken one, so the full card decides."""
    machine = Machine(tmp_path, monkeypatch, lines=LOST, readable=False)
    machine.used = LINE
    failure = machine.failure()
    assert not isinstance(failure, CardStopped) and 'gpu_device_lost' in failure.message
