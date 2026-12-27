# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UL-PROC-3: a helper program is waited for at most 5 s after a kill and then left alone."""
import errno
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
    helper_process.reset_for_tests()
    yield
    helper_process.reset_for_tests()


@pytest.mark.parametrize('ends, returncode, left_running', [('exit', 0, False), ('kill', None, False),
                                                            ('never', None, True)])
def test_every_wait_has_an_end(ends, returncode, left_running):
    """UL-PROC-3."""
    program = Program(ends)
    result = helper_process.run(['helper'], timeout_s=2, popen=program)
    assert (result.returncode, result.left_running, result.ok) == (returncode, left_running, ends == 'exit')
    assert program.killed is (ends != 'exit')
    assert program.waits[1:] == ([] if ends == 'exit' else [5.0])


def test_a_stop_ends_a_program_before_its_time():
    """#756: and the program is not taken for a stuck one."""
    asked = []
    program = Program('kill')
    result = helper_process.run(['helper'], timeout_s=60, popen=program, stop_asked=lambda: asked.append(1) or len(asked) == 3)
    assert (result.returncode, program.killed, len(asked)) == (None, True, 3)
    assert not helper_process.is_left_running('helper')
    assert helper_process.run(['helper'], timeout_s=0, popen=Program('kill'), stop_asked=lambda: False).returncode is None
    assert helper_process.run(['helper'], timeout_s=2, popen=Program('exit'), stop_asked=lambda: True).ok


def test_a_program_that_could_not_be_ended_is_not_started_again():
    """UL-PROC-3: or one more program and one more reading thread would stay behind at each sample."""
    helper_process.run(['stopped'], timeout_s=2, popen=Program('kill'))
    helper_process.run(['stuck', '-q'], timeout_s=2, popen=Program('never'))
    started = []
    with pytest.raises(helper_process.LeftRunning):
        helper_process.run(['stuck', '--other'], timeout_s=2, popen=started.append)
    assert started == [] and helper_process.is_left_running('stuck')
    assert helper_process.run(['stopped'], timeout_s=2, popen=Program('exit')).ok


def test_readers_held_by_a_child_of_the_program_do_not_pile_up(monkeypatch):
    """UL-PROC-3: the program ends, its child keeps the pipe; it is started again as soon as one child has ended."""
    monkeypatch.setattr(helper_process, 'READ_WAIT_SECONDS', 0)
    children = []

    class Held(io.BytesIO):
        def __init__(self):
            super().__init__()
            self.ended = threading.Event()
            children.append(self)

        def read1(self, size=-1):
            self.ended.wait(10)
            return b''

    def started(args, **kwargs):
        program = Program('exit')
        program.stdout = Held()
        return program
    try:
        for _ in range(helper_process.MAX_LATE_READERS):
            assert helper_process.run(['parent'], timeout_s=2, popen=started).truncated
        with pytest.raises(OSError) as refused:
            helper_process.run(['parent'], timeout_s=2, popen=started)
        assert refused.value.errno == errno.EAGAIN and not isinstance(refused.value, helper_process.LeftRunning)
        assert len(children) == helper_process.MAX_LATE_READERS and not helper_process.is_left_running('parent')
        assert helper_process.run(['other'], timeout_s=2, popen=started).returncode == 0
        reader = helper_process._late['parent'][0]
        children[0].ended.set()
        reader.join(10)
        assert helper_process.run(['parent'], timeout_s=2, popen=started).returncode == 0
    finally:
        for child in children:
            child.ended.set()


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
