# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which kernel lines are a lasting fault of this render or its card (#756 UL-HANG-2)."""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import card_fault, kernel_log
from sethlans_worker_agent.unreal_executor.card_fault import (
    EARLY_LEAD_SECONDS, EARLY_TIMEOUT_SECONDS, FAULT_LEAD_SECONDS, FaultReader, find)
from sethlans_worker_agent.unreal_executor.kernel_log import Entry

BOOT = 'a' * 32
SLOT = (0, 3, 0)
OURS = frozenset({5408, 5409})
STARTED = 100.0

XID = ('NVRM: Xid (PCI:0000:03:00): 109, pid={pid}, name=UnrealEditor-Cmd, Ch 00000096, '
       'errorString CTX SWITCH TIMEOUT, Info 0x1')
XID_NO_PID = 'NVRM: Xid (PCI:0000:03:00): 109, errorString CTX SWITCH TIMEOUT, Info 0x1'
AMD = 'amdgpu 0000:03:00.0: amdgpu: '
RING = AMD + 'ring gfx_0.0.0 timeout, signaled seq=11394, emitted seq=11396'
PROCESS = AMD + 'Process information: process UnrealEditor pid 5408 thread UnrealEditor pid 5409'
STARTING = AMD + 'Starting gfx_0.0.0 ring reset'
RING_FAILED = AMD + 'Ring gfx_0.0.0 reset failed'
NO_RECOVERY = AMD + 'GPU recovery disabled.'
SOFT = AMD + 'ring gfx_0.0.0 timeout, but soft recovered'
RING_OK = AMD + 'Ring gfx_0.0.0 reset succeeded'
BEGIN = AMD + 'GPU reset begin!'
HALF_WAY = AMD + 'GPU reset succeeded, trying to resume'
RESET_OK = AMD + 'GPU reset(1) succeeded!'
RESET_FAILED = AMD + 'GPU reset(1) failed'
RESET_ENDED = AMD + 'GPU reset end with ret = -19'
WEDGED_OK = 'amdgpu 0000:03:00.0: [drm] device wedged, but recovered through reset'


def fault(*messages, boot=BOOT, at=STARTED + 1, since=STARTED) -> str:
    return find([Entry(boot, int(at * 1_000_000), message) for message in messages], SLOT, OURS, BOOT, STARTED, since)


@pytest.mark.parametrize('message', [
    XID.format(pid=5408),
    XID.format(pid="'<unknown>'"),
    XID.format(pid="''"),
    XID_NO_PID,
    XID.format(pid=5409).replace('0000:03:00', '0000:03:00.0'),
    XID.format(pid=5409).replace('PCI:0000:03:00', 'PCI:0000:03:00 GPU-I:01 GPU-CI:00'),
])
def test_xid_109_of_our_process_or_our_card(message):
    assert fault(message) == 'Xid 109'


@pytest.mark.parametrize('message', [
    XID.format(pid=77),                                           # another program on our card
    XID.format(pid=77).replace('pid=77,', 'pid=77'),              # a PID decides, whatever follows it
    XID.format(pid='9' * 5000),
    XID.format(pid=5408).replace('0000:03:00', '0000:04:00'),     # our process on another card
    XID_NO_PID.replace('0000:03:00', '0000:04:00'),
    XID.format(pid=5408).replace(' 109,', ' 13,'),                # not a lasting one
    XID.format(pid=5408).replace(' 109,', ' 1091,'),
    'other: ' + XID.format(pid=5408),
    "NVRM: Xid (PCI:0000:04:00): 13, pid=77, name=x\n" + XID.format(pid=5408),  # a program's name may hold anything
    BEGIN.replace('0000:03:00.0', '0000:04:00.0'),
    AMD + ' Process GPU reset begin! pid 77 thread x pid 78',
    SOFT,
    RING_OK,
    RESET_OK,
])
def test_lines_that_are_not_a_lasting_fault_of_ours(message):
    assert fault(message) == ''


def test_an_entry_from_before_the_start_or_of_another_boot_does_not_count():
    message = XID.format(pid=5408)
    assert fault(message, at=STARTED) == ''
    assert fault(message, boot='b' * 32) == ''


def test_a_fault_the_render_has_long_got_over_does_not_count():
    """It was reported well before the render went silent; one shortly before may well be the reason."""
    for message, name in ((XID.format(pid=5408), 'Xid 109'), (BEGIN, 'GPU reset')):
        assert fault(message, at=1000.0, since=1000.0 + FAULT_LEAD_SECONDS) == ''
        assert fault(message, at=1000.0, since=999.0 + FAULT_LEAD_SECONDS) == name


@pytest.mark.parametrize('messages, expected', [
    ((RING, PROCESS), ''),                                          # kernel 6.12 cured the ring and says nothing
    ((RING, PROCESS, STARTING), ''),                                # 6.14: the same
    ((RING, SOFT), ''),
    ((RING, PROCESS, STARTING, RING_OK), ''),
    ((RING, STARTING, RING_FAILED), 'ring reset failed'),
    ((RING, STARTING, RING_FAILED.replace('failed', 'failure')), 'ring reset failed'),
    ((RING, NO_RECOVERY), 'GPU recovery disabled'),
    ((RING, STARTING, RING_FAILED, BEGIN), 'GPU reset'),
    ((BEGIN.replace(': amdgpu: ', ': ') + '. Source:  2',), 'GPU reset'),       # newer kernels name the driver once
    ((BEGIN, HALF_WAY), 'GPU reset'),
    ((BEGIN, RING, SOFT), 'GPU reset'),                             # these cure no reset
    ((BEGIN, HALF_WAY, RESET_OK), ''),
    ((BEGIN, WEDGED_OK), ''),
    ((BEGIN, WEDGED_OK.replace('wedged, but recovered through reset', 'wedged with method 0x1, no recovery needed')), ''),
    ((BEGIN, WEDGED_OK.replace('but recovered through reset', 'needs recovery')), 'GPU reset'),
    ((BEGIN, RESET_OK.replace('0000:03:00.0', '0000:04:00.0')), 'GPU reset'),   # another card recovered
    ((BEGIN, RESET_OK, BEGIN), 'GPU reset'),
    ((BEGIN, RESET_FAILED), 'GPU reset failed'),
    ((RESET_FAILED + ' with error -110',), 'GPU reset failed'),     # 7.0; the beginning is no longer in the entries
    ((BEGIN, RESET_ENDED), 'GPU reset failed'),                     # the card is gone from the bus
    ((BEGIN, RESET_FAILED, RESET_ENDED, BEGIN, RESET_OK), ''),      # a later try went well
    ((RESET_FAILED.replace('0000:03:00.0', '0000:04:00.0'),), ''),
])
def test_an_amd_fault_lasts_until_the_card_recovered(messages, expected):
    assert fault(*messages) == expected


class TestFaultReader:

    @staticmethod
    def reader(read, boot_id=BOOT):
        return FaultReader(('journalctl',), {'PATH': '/usr/bin'}, SLOT, STARTED, 'stop asked', read=read,
                           boot_id=lambda: boot_id)

    def test_one_look_uses_the_render_s_card_processes_and_silence(self):
        calls = []

        def read(*args, timeout_s):
            calls.append((*args, timeout_s))
            return [Entry(BOOT, 101_000_000, XID.format(pid=5408))]

        reader = self.reader(read)
        assert reader.fault([5408], 200.0) == 'Xid 109'
        assert reader.fault([1], 200.0) == ''
        assert reader.fault([5408], 900.0) == ''
        assert calls == [(('journalctl',), {'PATH': '/usr/bin'}, 'stop asked', kernel_log.TIMEOUT_SECONDS)] * 3

    def test_without_a_boot_id_the_log_is_not_read(self):
        assert self.reader(lambda *_args: pytest.fail('read'), boot_id='').fault([5408], 200.0) == ''

    def test_an_unreadable_log_is_no_fault(self):
        reader = self.reader(lambda *_args, **_kwargs: None)
        assert reader.fault([5408], 200.0) == '' and reader.standing([5408], 200.0) is None


class TestAnEarlyLook:
    """#842: before the whole no-progress limit the driver may still be bringing the card back."""

    @staticmethod
    def look(*lines, since=200.0):
        """``lines``: (second, message), as far as the log goes at this look."""
        def read(*_args, timeout_s):
            assert timeout_s == EARLY_TIMEOUT_SECONDS
            return [Entry(BOOT, at * 1_000_000, message) for at, message in lines]

        return TestFaultReader.reader(read).standing([5408], since)

    def test_only_an_xid_that_names_the_render_is_sure_at_once(self):
        assert self.look((210, XID.format(pid=5408)), (211, XID_NO_PID)).lasts(None)
        unnamed = self.look((210, XID_NO_PID))
        assert unnamed.fault == 'Xid 109' and not unnamed.lasts(None) and not unnamed.lasts(unnamed)
        assert self.look((210, XID.format(pid=77))) is None

    @pytest.mark.parametrize('message', [RING_FAILED, NO_RECOVERY, BEGIN, RESET_FAILED, RESET_ENDED])
    def test_an_amd_fault_needs_a_second_look_that_says_the_same(self, message):
        first = self.look((210, message))
        assert not first.lasts(None) and self.look((210, message)).lasts(first)

    @pytest.mark.parametrize('first, second, lasts', [
        ([(210, RING_FAILED)], [(211, BEGIN)], False),                      # the reset has just begun
        ([(210, BEGIN)], [(212, RESET_OK), (300, BEGIN)], False),           # cured; this is another one
        ([(210, BEGIN)], [(212, RESET_OK), (300, RING_FAILED)], False),     # cured; a new fault
        ([(210, BEGIN)], [(212, RESET_FAILED), (300, BEGIN)], False),       # the next try is under way
        ([(210, BEGIN)], [(212, RESET_FAILED)], True),
        ([(210, NO_RECOVERY)], [(220, NO_RECOVERY), (230, NO_RECOVERY)], True),  # said again at each timeout
    ])
    def test_a_recovery_in_progress_at_the_second_look_is_waited_for(self, first, second, lasts):
        assert self.look(*first, *second).lasts(self.look(*first)) is lasts

    @pytest.mark.parametrize('message', [XID.format(pid=5408), BEGIN])
    def test_a_fault_the_render_worked_on_after_waits_for_the_whole_limit(self, message):
        assert self.look((210, message), since=210.0 + EARLY_LEAD_SECONDS) is None
        assert self.look((210, message), since=209.0 + EARLY_LEAD_SECONDS) is not None


@pytest.mark.parametrize('mark, expected', [
    (lambda _pid: SimpleNamespace(boot_id='AAAAAAAA-aaaa-aaaa-aaaa-aaaaaaaaaaaa'), BOOT),
    (lambda _pid: SimpleNamespace(boot_id=''), ''),                # a system without one
    (lambda _pid: 1 / 0, ''),
])
def test_boot_id_is_written_as_the_journal_does(monkeypatch, mark, expected):
    monkeypatch.setattr(card_fault.process_mark, 'start_mark', mark)
    assert card_fault.current_boot_id() == expected
