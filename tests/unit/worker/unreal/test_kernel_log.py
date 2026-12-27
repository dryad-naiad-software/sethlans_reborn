# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one bounded look at the kernel log (#756 UL-HANG-2): what is kept, and every way it is unreadable."""
import io
import json
import os
import subprocess
import sys

import pytest

from sethlans_worker_agent.unreal_executor import kernel_log, system_table
from sethlans_worker_agent.unreal_executor.kernel_log import MAX_BYTES, Entry
from sethlans_worker_agent.utils import helper_process

BOOT = '0123456789abcdef0123456789abcdef'


def line(**changes) -> bytes:
    fields = {'_BOOT_ID': BOOT, '__MONOTONIC_TIMESTAMP': '5000000', 'MESSAGE': 'hello', '_TRANSPORT': 'kernel', **changes}
    return json.dumps(fields).encode() + b'\n'


class FakeProgram:
    """A ``Popen`` that writes ``output`` and ends with ``code``, or only at the kill (``code`` ``None``)."""

    pid = 4321

    def __init__(self, output=b'', code=0):
        self.stdout, self.returncode, self.killed, self.args, self.env = io.BytesIO(output), code, False, None, None

    def __call__(self, args, env, **_kwargs):
        self.args, self.env = args, env
        return self

    def kill(self):
        self.killed, self.returncode = True, -9

    def wait(self, timeout):
        if self.returncode is None:
            raise subprocess.TimeoutExpired('x', timeout)
        return self.returncode


@pytest.fixture(autouse=True)
def _no_real_group(monkeypatch):
    monkeypatch.delattr(helper_process.os, 'killpg', raising=False)
    helper_process.reset_for_tests()
    yield
    helper_process.reset_for_tests()


def read(program, stop_asked=lambda: False):
    # an existing program: the look-up in PATH is the real one
    return kernel_log.read((sys.executable, '-k'), {'PATH': ''}, stop_asked, popen=program)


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


@pytest.mark.parametrize('program', [
    FakeProgram(b'', 0),                                  # no right to the log
    FakeProgram(line(), 1),
    FakeProgram(line() + b' ' * MAX_BYTES, 0),            # too much: the newest would be cut
], ids=['empty', 'exit code', 'too much'])
def test_an_unreadable_log_is_none(program):
    assert read(program) is None
    assert not program.killed


def test_a_slow_program_is_ended_and_its_output_not_used(monkeypatch):
    monkeypatch.setattr(kernel_log, 'TIMEOUT_SECONDS', 0)
    program = FakeProgram(line(), None)
    assert read(program) is None and program.killed


def test_a_stop_of_the_job_ends_the_look_early():
    asked = []
    program = FakeProgram(line(), None)
    assert read(program, stop_asked=lambda: asked.append(1) or len(asked) == 2) is None
    assert program.killed and len(asked) == 2


def test_a_program_that_could_not_be_ended_is_not_started_again(monkeypatch):
    """UL-PROC-3: an ordinary unreadable log for the render."""
    monkeypatch.setattr(helper_process, '_left', {sys.executable})
    program = FakeProgram(line())
    assert read(program) is None and program.args is None


def test_only_kernel_messages_are_asked_for():
    assert '-k' in system_table.LINUX.kernel_log and not system_table.WINDOWS.kernel_log


def test_no_such_program_or_a_failed_start_is_none():
    def refused(*_args, **_kwargs):
        raise PermissionError('no')

    assert kernel_log.read(system_table.LINUX.kernel_log, {'PATH': ''}, popen=refused) is None  # never started
    assert kernel_log.read((sys.executable,), dict(os.environ), popen=refused) is None
