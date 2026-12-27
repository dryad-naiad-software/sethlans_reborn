# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UL-MEM-3: RAM figures on Linux from ``/proc``, read beside the job thread."""
import pytest

from sethlans_worker_agent.unreal_executor import linux_memory, process_memory, session_ram
from sethlans_worker_agent.unreal_executor.process_memory import ProcessMemoryError, ProcessMemoryGone
from sethlans_worker_agent.unreal_executor.runner_ram import PhaseRam, RunnerRam

from ._runner_fakes import Clock, FakePs

KB, MB = 1024, 1024 * 1024
STATUS = ('Name:\tUnreal\nState:\tS (sleeping)\nVmRSS:\t900 kB\nRssAnon:\t700 kB\nVmData:\t5000 kB\nVmStk:\t100 kB\n'
          'VmSwap:\t30 kB\n')


@pytest.fixture
def proc(tmp_path, monkeypatch):
    monkeypatch.setattr(linux_memory, 'PROC', tmp_path)

    def write(name, text):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    write('sys/vm/overcommit_memory', '0\n')
    write('7/status', STATUS)
    return write


@pytest.mark.parametrize('mode, share, figures', [
    ('0', 'Pss:\t800 kB\nPss_Anon:\t600 kB\n', (800, 830)),
    ('1', None, (700, 730)),            # the share cannot be read: the private pages
    ('2', 'Pss:\t800 kB\n', (800, 5100)),  # strict accounting counts every private writable page
])
def test_a_process_counts_its_share_and_what_the_limit_counts(proc, mode, share, figures):
    """UL-MEM-3."""
    proc('sys/vm/overcommit_memory', mode + '\n')
    if share is not None:
        proc('7/smaps_rollup', '5581-7ffd ---p 00000000 00:00 0 [rollup]\n' + share)
    assert linux_memory.ws_and_commit(7) == tuple(size * KB for size in figures)


def test_ended_and_unreadable_stay_apart(proc):
    """UL-MEM-3: a zombie has given its memory back; a missing figure is unknown, never 0."""
    proc('8/status', 'Name:\tUnreal\nState:\tZ (zombie)\n')
    proc('9/status', STATUS.replace('VmSwap', 'Other'))
    for pid in (6, 8):
        with pytest.raises(ProcessMemoryGone):
            linux_memory.ws_and_commit(pid)
    with pytest.raises(ProcessMemoryError, match='VmSwap') as caught:
        linux_memory.ws_and_commit(9)
    assert not isinstance(caught.value, ProcessMemoryGone)


def test_the_commit_limit_counts_only_when_the_system_enforces_it(proc):
    """UL-MEM-3: otherwise there is no limit; an unreadable one is an error, not "no limit"."""
    proc('meminfo', 'MemTotal: 90 kB\nCommitLimit:  1000 kB\nCommitted_AS:  1200 kB\nHugePages_Total:  0\n')
    assert linux_memory.commit_headroom() == linux_memory.NOT_LIMITED
    proc('sys/vm/overcommit_memory', '2\n')
    assert linux_memory.commit_headroom() == -200 * KB
    proc('sys/vm/overcommit_memory', 'what\n')
    with pytest.raises(ProcessMemoryError):
        linux_memory.commit_headroom()


def test_the_common_functions_answer_from_proc_on_linux(proc, monkeypatch):
    """UL-MEM-3: the RAM gate and the runner call these two."""
    monkeypatch.setattr(process_memory, 'sys', type('Sys', (), {'platform': 'linux'}))
    assert process_memory.private_ws_and_commit(7) == (700 * KB, 730 * KB)
    assert process_memory.commit_headroom() == linux_memory.NOT_LIMITED


class Reading:
    """A ``SessionRam`` whose thread runs when the test says so."""

    def __init__(self, figures):
        self.clock, self.work = Clock(0.0), []
        self.ram = session_ram.SessionRam(lambda pid: self._figure(figures[pid]), self.work.append, self.clock)

    @staticmethod
    def _figure(value):
        if isinstance(value, Exception):
            raise value
        return value

    def finish(self, seconds=0.0):
        self.clock.now += seconds
        self.work.pop()()


def test_the_sums_come_at_a_later_call_and_never_block():
    """UL-MEM-3: one reading at a time; what has ended counts nothing."""
    reading = Reading({1: (10, 20), 2: (5, 50), 3: ProcessMemoryGone('ended'), 4: (900, 900)})
    ended = FakePs(4)
    ended.alive = False  # its PID may have been another program's at the read
    procs = [FakePs(1), FakePs(2), FakePs(3), ended]
    assert reading.ram.poll(procs) is None and reading.ram.poll(procs) is None
    assert len(reading.work) == 1
    reading.finish()
    assert reading.ram.poll(procs) == session_ram.Sums(ws=15, commit=70, largest_commit=50, counted=2)


def test_a_reading_that_does_not_come_is_a_failure():
    """UL-MEM-3: a process stuck in the driver may never answer."""
    reading = Reading({1: (10, 20)})
    reading.ram.poll([FakePs(1)])
    reading.clock.now = session_ram.STUCK_SECONDS + 1
    assert isinstance(reading.ram.poll([FakePs(1)]), str) and len(reading.work) == 1


def test_a_slow_reading_is_followed_by_a_pause():
    """UL-MEM-3: the program waits while its memory is walked."""
    reading = Reading({1: (10, 20)})
    reading.ram.poll([FakePs(1)])
    reading.finish(seconds=0.4)
    reading.clock.now = 1.0
    reading.ram.poll([FakePs(1)])
    assert reading.work == []
    reading.clock.now = 4.1  # 0.4 s of reading, nine times that without one
    reading.ram.poll([FakePs(1)])
    assert len(reading.work) == 1


@pytest.mark.parametrize('second, expected', [
    ((1 * MB, 9 * MB), PhaseRam(ws_mb=4, commit_mb=9, process_commit_mb=9)),
    (ProcessMemoryError('no'), PhaseRam()),  # a gap: the peaks may have been in it
])
def test_the_launch_keeps_the_largest_sums(second, expected):
    """UL-MEM-3: no Job Object keeps a peak."""
    figures = {1: (4 * MB, 6 * MB)}
    reading = Reading(figures)
    ram = RunnerRam()
    ram._session = reading.ram
    for figure in (figures[1], second):
        figures[1] = figure
        ram.tick(None, (), [FakePs(1)])
        reading.finish()
    ram.tick(None, (), [FakePs(1)])
    assert ram.result() == expected
