# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A silent, busy render and a real program that prints a kernel log (#756 UL-HANG-2)."""
import json
import os
import sys

import pytest

from sethlans_worker_agent.unreal_executor import card_fault
from sethlans_worker_agent.unreal_executor.silence_watch import for_launch

BOOT = 'c' * 32
PRINT_FILE = 'import shutil, sys; shutil.copyfileobj(open(sys.argv[1], "rb"), sys.stdout.buffer)'
STOPPED = "The graphics card stopped answering (driver report: Xid 109)."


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
    assert watch.check(950.0, 45.0, False, {pid}) == expected


@pytest.mark.parametrize('new_line, new_file', [(650.0, False), (45.0, True)])
def test_a_fault_from_before_later_work_does_not_end_the_render(watch, tmp_path, new_line, new_file):
    """The render wrote a line or a file ten minutes after the fault, then went silent for another reason."""
    watch.check(640.0, 45.0, None, {4242})
    if new_file:
        (tmp_path / 'output' / 'frame.0001.png').write_bytes(b'x')
    watch.check(650.0, new_line, None, {4242})
    assert watch.check(1550.0, new_line, False, {4242}) == ''
    assert watch.check(1552.0, new_line, True, {4242}) == ''
