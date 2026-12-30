# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A silent, busy render and a real program that prints a kernel log (#756 UL-HANG-2, #842)."""
import json
import os
import shutil
import sys
import time

import pytest

from sethlans_worker_agent.unreal_executor import card_fault, kernel_log, system_table
from sethlans_worker_agent.unreal_executor.silence_watch import for_launch

BOOT = 'c' * 32
PRINT_FILE = 'import shutil, sys; shutil.copyfileobj(open(sys.argv[1], "rb"), sys.stdout.buffer)'
STOPPED = 'Xid 109'


@pytest.fixture()
def watch(tmp_path, monkeypatch):
    """A render on 0000:0a:00.0 with PID 4242, started at 10 s; its driver reports a fault at 50 s."""
    entries = [(40, None)] + [
        (50, f'NVRM: Xid (PCI:0000:0A:00): 109, pid={pid}, name=UnrealEditor-Cmd, Ch 00000096, errorString CTX SWITCH '
         'TIMEOUT, Info 0x1') for pid in (999, 4242)]
    log = tmp_path / 'kernel.json'
    log.write_text(''.join(json.dumps({
        '_BOOT_ID': BOOT, '_TRANSPORT': 'kernel', '__MONOTONIC_TIMESTAMP': str(seconds * 1_000_000),
        'MESSAGE': message}) + '\n' for seconds, message in entries), encoding='utf-8')
    monkeypatch.setattr(card_fault.process_mark, 'start_mark',
                        lambda _pid: card_fault.process_mark.StartMark(1, BOOT))
    (tmp_path / 'output').mkdir()
    return for_launch((sys.executable, '-c', PRINT_FILE, str(log)), dict(os.environ), 'pci:0000:0a:00.0', 10.0, 900.0,
                      lambda: False, tmp_path / 'output')


@pytest.mark.parametrize('pid, expected', [(4242, STOPPED), (1, '')])
def test_a_fault_of_the_render_s_own_process_ends_it(watch, pid, expected):
    assert watch.check(105.0, 45.0, None, {pid}) == expected  # #842: after a minute
    assert watch.check(950.0, 45.0, False, {pid}) == expected


@pytest.mark.parametrize('new_line, new_file', [(650.0, False), (45.0, True)])
def test_a_fault_from_before_later_work_does_not_end_the_render(watch, tmp_path, new_line, new_file):
    """The render wrote a line or a file ten minutes after the fault, then went silent for another reason."""
    watch.check(75.0, 45.0, None, {4242})
    if new_file:
        (tmp_path / 'output' / 'frame.0001.png').write_bytes(b'x')
    watch.check(650.0, new_line, None, {4242})
    assert watch.check(710.0, new_line, None, {4242}) == ''
    assert watch.check(1550.0, new_line, False, {4242}) == ''
    assert watch.check(1552.0, new_line, True, {4242}) == ''


@pytest.mark.skipif(shutil.which('journalctl') is None, reason='needs journalctl')
def test_the_real_system_log_is_read_or_said_to_be_unreadable():
    """What this account may read depends on the computer; what it gives is of this boot and by our clock."""
    before = time.monotonic()
    entries = kernel_log.read(system_table.LINUX.kernel_log, dict(os.environ))
    assert time.monotonic() - before < kernel_log.TIMEOUT_SECONDS + 10
    assert not entries or {entry.boot_id for entry in entries} == {card_fault.current_boot_id()}
    assert all(0 < entry.monotonic_us <= time.monotonic() * 1_000_000 for entry in entries or ())
