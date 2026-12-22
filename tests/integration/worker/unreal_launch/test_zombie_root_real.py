# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #625: exit confirmation with a real zombie root whose child is still alive (POSIX)."""
import os
import subprocess
import sys
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import process_runner

PARENT = ('import subprocess, sys, time\n'
          'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.DEVNULL)\n'
          'print(child.pid, flush=True)\n'
          'time.sleep(60)\n')


class _Unkillable(psutil.Process):
    def kill(self):
        pass


@pytest.mark.skipif(not hasattr(os, 'waitid'), reason='needs zombies and os.waitid (POSIX)')
def test_a_live_child_of_a_zombie_root_is_reported():
    """#625: the zombie root's snapshot is ``[root]`` alone; the child is only in the earlier one."""
    root = subprocess.Popen([sys.executable, '-c', PARENT], stdout=subprocess.PIPE, text=True)
    child = None
    try:
        child = _Unkillable(int(root.stdout.readline()))
        spec = SimpleNamespace(spill=None, ram_target=None, phase='render', first_output_dir=None,
                               on_first_output=None, excluded_images=frozenset())
        runner = process_runner.ProcessRunner(spec, windows=False, exit_wait_s=0.2)
        runner.proc, runner._snapshot = root, [psutil.Process(root.pid), child]
        root.kill()
        os.waitid(os.P_PID, root.pid, os.WEXITED | os.WNOWAIT)  # exited, not reaped
        assert [pid for pid, _exe in runner._confirm()] == [child.pid]
    finally:
        if child is not None and child.is_running():
            psutil.Process.kill(child)
        root.kill()
        root.communicate(timeout=30)
