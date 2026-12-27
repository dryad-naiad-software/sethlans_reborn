# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UL-ZEN-2, UL-PROC-3, UL-MEM-3: the system calls behind the Linux checks, on real files and processes."""
import os
import subprocess
import sys

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import linux_memory, zen_private, zen_start, zen_table
from sethlans_worker_agent.utils import helper_process
from tests._unreal_system import LINUX, pin_system

from ._children import SLEEP, alive, wait_until
from ._linux_engine import engine, python_env

posix_files = pytest.mark.skipif(not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'geteuid'),
                                 reason='needs O_NOFOLLOW and flock')
needs_proc = pytest.mark.skipif(not os.path.exists('/proc/self/status'), reason='needs /proc')


@posix_files
def test_the_lock_file_is_free_held_or_not_a_file(tmp_path, monkeypatch):
    """UL-ZEN-2: a lock held through another handle is seen; a link in its place is not followed."""
    import fcntl
    data = zen_private.zen_data_dir(str(tmp_path), 0)
    os.makedirs(data)
    lock = os.path.join(data, zen_start.LOCK_FILE)
    assert zen_start.lock_problem(str(tmp_path), 0) == ''
    with open(lock, 'w') as handle:
        still_open = []
        with monkeypatch.context() as patch:  # as when a program being started shares the open file
            patch.setattr(os, 'close', still_open.append)
            assert zen_start.lock_problem(str(tmp_path), 0) == ''
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)  # also shows that the check gave its lock back
        assert zen_start.lock_problem(str(tmp_path), 0) == zen_start.LOCK_HELD
        os.close(still_open.pop())
    os.rename(lock, lock + '2')
    os.symlink(lock + '2', lock)
    assert zen_start.lock_problem(str(tmp_path), 0) == zen_start.LOCK_UNREADABLE


@posix_files
def test_the_server_table_is_read_without_following_a_link(tmp_path, monkeypatch):
    """UL-ZEN-2: this process counts as the running program; a table of another account is refused."""
    entry = os.getpid().to_bytes(4, 'little') + (8668).to_bytes(2, 'little') + bytes(58)
    table = tmp_path / 'table'
    table.write_bytes(bytes(64) + entry + bytes(200_000))
    assert zen_table.problem(str(table), 8668) == zen_table.OLD_ENTRY
    assert zen_table.problem(str(table), 8669) == ''
    (tmp_path / 'link').symlink_to(table)
    os.mkfifo(tmp_path / 'pipe')  # must not wait for a writer
    for name in ('link', 'pipe'):
        assert zen_table.problem(str(tmp_path / name), 8669) == zen_table.UNREADABLE
    monkeypatch.setattr(os, 'geteuid', lambda: os.getuid() + 1)
    assert zen_table.problem(str(table), 8669) == zen_table.FOREIGN


@needs_proc
def test_the_slots_zen_is_stopped_and_another_one_is_not(tmp_path, monkeypatch):
    """UL-ZEN-2: the same program with another data folder is somebody else's."""
    pin_system(monkeypatch, LINUX)
    zen = engine(tmp_path / 'ue', 'zenserver') / 'zenserver'
    folders = [zen_private.zen_data_dir(str(tmp_path), 0), str(tmp_path / 'users' / 'zen')]
    ours, users = [subprocess.Popen([str(zen), '-c', SLEEP.format(seconds=120), '--data-dir', folder],
                                    env=python_env(), stdin=subprocess.DEVNULL) for folder in folders]
    try:
        assert zen_start.stop_slot_zen(str(tmp_path), 0) == []
        assert not alive(ours.pid) and users.poll() is None
    finally:
        for proc in (ours, users):
            proc.kill()
            proc.wait(30)


@needs_proc
def test_the_figures_of_this_process_and_the_system():
    """UL-MEM-3: the real files have what is read from them."""
    ws, commit = linux_memory.ws_and_commit(os.getpid())
    assert ws > 1 << 20 and commit > 1 << 20
    assert isinstance(linux_memory.commit_headroom(), int)


def test_a_helper_that_does_not_end_is_killed_with_what_it_started(tmp_path):
    """UL-PROC-3: its child holds the output open, and the call still returns."""
    started = tmp_path / 'child'
    code = ("import subprocess, sys, time; print('figures', flush=True); "
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); "
            "open(sys.argv[1], 'w').write(str(child.pid)); time.sleep(120)")
    python = getattr(sys, '_base_executable', None) or sys.executable

    def started_popen(*args, **kwargs):
        process = subprocess.Popen(*args, **kwargs)
        assert wait_until(lambda: started.exists() and started.read_text(), timeout=60)  # the clock starts after it
        return process
    result = helper_process.run([python, '-c', code, str(started)], timeout_s=0.2, popen=started_popen)
    child = int(started.read_text())
    try:
        assert (result.returncode, result.left_running) == (None, False) and b'figures' in result.output
        if hasattr(os, 'killpg'):
            assert wait_until(lambda: not alive(child))
    finally:
        if alive(child):
            psutil.Process(child).kill()
