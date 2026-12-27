# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one bounded look at the kernel log (#756 UL-HANG-2): what is kept, and every way it is unreadable."""
import json
import os
import subprocess
import sys

import pytest

from sethlans_worker_agent.unreal_executor import kernel_log
from sethlans_worker_agent.unreal_executor.kernel_log import MAX_BYTES, TIMEOUT_SECONDS, Entry

BOOT = '0123456789abcdef0123456789abcdef'


def line(**changes) -> bytes:
    fields = {'_BOOT_ID': BOOT, '__MONOTONIC_TIMESTAMP': '5000000', 'MESSAGE': 'hello', '_TRANSPORT': 'kernel', **changes}
    return json.dumps(fields).encode() + b'\n'


class FakeProgram:
    """A ``Popen`` that writes ``output`` and ends with ``code``, or never by itself (``code`` ``None``)."""

    def __init__(self, output=b'', code=0, dies=True):
        self.output, self.code, self.dies = output, code, dies
        self.now, self.killed, self.args, self.env = 0.0, False, None, None

    def __call__(self, args, stdout, env, **_kwargs):
        self.args, self.env = args, env
        stdout.write(self.output)
        stdout.flush()
        return self

    def poll(self):
        return self.code

    def kill(self):
        self.killed = True
        if self.dies:
            self.code = -9

    def wait(self, timeout):
        if self.code is None:
            self.now += timeout
            raise subprocess.TimeoutExpired('x', timeout)
        return self.code


def read(program, stop_asked=lambda: False):
    # an existing program: the look-up in PATH is the real one
    return kernel_log.read((sys.executable, '-k'), {'PATH': ''}, stop_asked, popen=program, clock=lambda: program.now)


def test_entries_come_back_in_the_order_of_the_log():
    program = FakeProgram(line(MESSAGE='first') + line(MESSAGE='second', __MONOTONIC_TIMESTAMP='6000000'))
    assert read(program) == [Entry(BOOT, 5000000, 'first'), Entry(BOOT, 6000000, 'second')]
    assert program.args[1:] == ['-k'] and program.env == {'PATH': ''}
    assert not program.killed


@pytest.mark.parametrize('bad', [
    line(MESSAGE=None),                          # over 4096 bytes
    line(MESSAGE=[78, 86, 82, 77]),              # not printable text
    line(_BOOT_ID=[BOOT, BOOT]),                 # a field given twice
    line(_BOOT_ID='x' * 32),
    line(_TRANSPORT='syslog'),                   # any program can write there
    line(_TRANSPORT=None),
    line(__MONOTONIC_TIMESTAMP='-1'),
    line(__MONOTONIC_TIMESTAMP='9' * 5000),
    line(__MONOTONIC_TIMESTAMP=5000000),
    b'{"MESSAGE": "no other field"}\n',
    b'["MESSAGE"]\n',
    b'-- No entries --\n',
    b'\xff\xfe\x00\n',
    b'[' * 200_000 + b'\n',                      # nested past Python's limit
    b'{"MESSAGE": "cut of',
], ids=['null', 'bytes', 'twice', 'boot id', 'syslog', 'no origin', 'negative', 'huge number', 'number', 'fields missing',
        'list', 'no JSON', 'no text', 'nested', 'cut'])
def test_an_entry_that_does_not_fit_is_skipped_alone(bad):
    assert kernel_log.parse(line(MESSAGE='before') + bad + b'\n' + line(MESSAGE='after')) == [
        Entry(BOOT, 5000000, 'before'), Entry(BOOT, 5000000, 'after')]


@pytest.mark.parametrize('program, killed', [
    (FakeProgram(b'', 0), False),                                             # no right to the log
    (FakeProgram(line(), 1), False),
    (FakeProgram(line(), None), True),                                        # too slow
    (FakeProgram(line() + b' ' * MAX_BYTES, None), True),                     # too much, still writing
    (FakeProgram(line() + b' ' * MAX_BYTES, 0), False),                       # too much: the newest would be cut
    (FakeProgram(line(), None, dies=False), True),                            # does not even end after the kill
], ids=['empty', 'exit code', 'slow', 'too much', 'too much and done', 'stays'])
def test_an_unreadable_log_is_none(program, killed):
    assert read(program) is None
    assert program.killed is killed
    assert program.now <= TIMEOUT_SECONDS + kernel_log.KILL_WAIT_SECONDS + 1


def test_a_stop_of_the_job_ends_the_look_early():
    program = FakeProgram(line(), None)
    assert read(program, stop_asked=lambda: program.now >= 0.2) is None
    assert program.killed and program.now < 1


def test_only_kernel_messages_are_asked_for():
    assert '-k' in kernel_log.JOURNALCTL


def test_no_such_program_or_a_failed_start_is_none():
    def refused(*_args, **_kwargs):
        raise PermissionError('no')

    assert kernel_log.read(kernel_log.JOURNALCTL, {'PATH': ''}, popen=refused) is None  # never started
    assert kernel_log.read((sys.executable,), dict(os.environ), popen=refused) is None
