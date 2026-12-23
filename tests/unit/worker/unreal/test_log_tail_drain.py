# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The bounded drain of the log tail after the exit (FR-UE-11 "Log tail"; moved there by issue #627)."""
from sethlans_worker_agent.unreal_executor.log_tail import LogTail

from ._runner_fakes import Clock


def test_the_drain_hands_over_what_is_left(tmp_path):
    """FR-UE-11: what the monitor had not read yet reaches the log rules."""
    path = tmp_path / 'render.log'
    path.write_bytes(b'one\ntwo\n')
    got, tail = [], LogTail(path)
    try:
        tail.drain(lambda lines, now: got.extend(lines), Clock())
    finally:
        tail.close()
    assert got == ['one', 'two']


def test_the_drain_stops_at_its_deadline_while_lines_keep_coming(tmp_path):
    """FR-UE-11: a process that keeps writing cannot hold the runner."""
    clock, got, tail = Clock(), [], LogTail(tmp_path / 'render.log')
    more = iter([['line']] * 100)  # bounded, so a lost deadline fails instead of hanging
    tail.read_new = lambda: next(more, [])

    def consume(lines, now):
        got.extend(lines)
        clock.now += 0.5
    tail.drain(consume, clock)
    assert len(got) == 4  # 2 s of drain at 0.5 s a read
