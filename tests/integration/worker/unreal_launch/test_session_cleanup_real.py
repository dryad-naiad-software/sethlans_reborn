# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #627: the clean-up without a Job Object, with real orphans, zombies and sessions (POSIX)."""
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import command, process_runner, process_tree, user_state
from sethlans_worker_agent.utils.process_scan import fresh_processes

from ._children import alive

pytestmark = pytest.mark.skipif(not hasattr(os, 'waitid'), reason='needs zombies and os.waitid (POSIX)')

IDLE = 'import time; time.sleep(60)'
# Starts an idle process and ends without waiting for it: an orphan in the root's session.
MIDDLE = ('import os, subprocess, sys\n'
          f'child = subprocess.Popen([sys.executable, "-c", "{IDLE}"], stdout=subprocess.DEVNULL)\n'
          'print(child.pid, flush=True)\n'
          'os._exit(0)\n')
# Ends at once, leaving the orphan and a process in a session of its own.
ROOT = ('import os, subprocess, sys\n'
        f'subprocess.run([sys.executable, "-c", {MIDDLE!r}], check=True)\n'
        f'other = subprocess.Popen([sys.executable, "-c", "{IDLE}"], stdout=subprocess.DEVNULL,\n'
        '                         start_new_session=True)\n'
        'print(other.pid, flush=True)\n'
        'os._exit(0)\n')
# Starts an idle process and never waits for it.
HOLDER = ('import subprocess, sys\n'
          f'child = subprocess.Popen([sys.executable, "-c", "{IDLE}"], stdout=subprocess.DEVNULL)\n'
          'print(child.pid, flush=True)\n'
          'sys.stdin.read()\n')


def _kill(proc):
    if proc.is_running():
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass


def test_an_orphan_of_the_session_is_killed_and_another_session_is_left_alone(tmp_path):
    """#627: both parents ended before any snapshot."""
    profile = str(tmp_path / 'ueprofile')
    launch = command.UeLaunch(phase='render', pilot=False, args=(sys.executable, '-c', ROOT),
                              env=dict(os.environ, **user_state.isolation_env(profile)),
                              cwd=str(tmp_path), profile=profile)
    spec = SimpleNamespace(launch=launch, stdout_path=tmp_path / 'root.txt', spill=None, ram_target=None,
                           phase='render', first_output_dir=None, on_first_output=None,
                           excluded_images=frozenset())
    runner = process_runner.ProcessRunner(spec, windows=False, exit_wait_s=10)
    started = []
    try:
        runner.start()
        os.waitid(os.P_PID, runner.proc.pid, os.WEXITED | os.WNOWAIT)  # exited, not reaped: a zombie
        started = [psutil.Process(int(pid)) for pid in spec.stdout_path.read_text().split()]
        orphan, other = started
        assert orphan in runner._session.members(fresh_processes())
        assert runner.proc.wait(timeout=30) == 0
        assert runner.confirm_exit() == ()
        assert not alive(orphan.pid) and alive(other.pid)
    finally:
        for proc in started:
            _kill(proc)
        if runner.proc is not None:
            runner.proc.kill()
            runner.proc.wait(timeout=30)


def test_a_zombie_that_nobody_reaps_is_gone_at_once():
    """#627: its living parent never waits, so the PID stays."""
    holder = subprocess.Popen([sys.executable, '-c', HOLDER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True)
    child = None
    try:
        child = psutil.Process(int(holder.stdout.readline()))
        started = time.monotonic()
        assert process_tree.confirm_fallback_exit([child], frozenset(), timeout_s=30) == ()
        assert time.monotonic() - started < 15  # not the 30 s of a wait on the PID
        assert child.status() == psutil.STATUS_ZOMBIE
    finally:
        if child is not None:
            _kill(child)
        holder.kill()
        holder.communicate(timeout=30)
