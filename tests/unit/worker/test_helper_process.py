# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UL-PROC-3: a helper program is waited for at most 5 s after a kill and then left alone."""
import io
import subprocess
import threading

import pytest

from sethlans_worker_agent.utils import helper_process


class Program:
    """``ends``: on its own (``'exit'``), at the kill, or never."""

    pid = 4321

    def __init__(self, ends, output=b'figures\n'):
        self.ends, self.stdout, self.returncode, self.waits, self.killed = ends, io.BytesIO(output), None, [], False

    def __call__(self, args, **kwargs):
        self.kwargs = kwargs
        return self

    def kill(self):
        self.killed = True

    def wait(self, timeout):
        self.waits.append(timeout)
        if self.ends == 'exit' or (self.ends == 'kill' and self.killed):
            self.returncode = 0 if self.ends == 'exit' else -9
            return self.returncode
        raise subprocess.TimeoutExpired('helper', timeout)


@pytest.fixture(autouse=True)
def _no_real_group(monkeypatch):
    monkeypatch.delattr(helper_process.os, 'killpg', raising=False)


@pytest.mark.parametrize('ends, returncode, left_running', [('exit', 0, False), ('kill', None, False),
                                                            ('never', None, True)])
def test_every_wait_has_an_end(ends, returncode, left_running):
    """UL-PROC-3."""
    program = Program(ends)
    result = helper_process.run(['helper'], timeout_s=2, popen=program)
    assert (result.returncode, result.left_running, result.ok) == (returncode, left_running, ends == 'exit')
    assert program.killed is (ends != 'exit')
    assert program.waits[1:] == ([] if ends == 'exit' else [5.0])


def test_the_output_is_cut_at_the_limit():
    """UL-PROC-3: cut output is not a good answer."""
    result = helper_process.run(['helper'], timeout_s=2, max_output=4, popen=Program('exit'))
    assert (result.output, result.truncated, result.ok) == (b'figu', True, False)


def test_output_that_does_not_come_in_time_is_not_a_good_answer(monkeypatch):
    """UL-PROC-3: one card of two must not read as the whole list."""
    monkeypatch.setattr(helper_process, 'READ_WAIT_SECONDS', 0.05)
    more, chunks = threading.Event(), iter([b'card 1\n'])

    class Slow(io.BytesIO):
        def read1(self, size=-1):
            return next(chunks, None) or (more.wait(10) and b'')
    program = Program('exit')
    program.stdout = Slow()
    result = helper_process.run(['helper'], timeout_s=2, popen=program)
    more.set()
    assert (result.returncode, result.truncated, result.ok) == (0, True, False)
