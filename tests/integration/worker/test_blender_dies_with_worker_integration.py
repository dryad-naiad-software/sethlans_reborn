# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker that dies hard takes its Blender with it (#610): a small parent
process starts a Python stand-in through ``blender_process``, the parent is
killed, and the stand-in must be gone.
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[3]
# Not the venv's redirector on Windows: the pid started must be the Python that runs.
PYTHON = getattr(sys, '_base_executable', None) or sys.executable

PARENT = """
import subprocess, sys
from sethlans_worker_agent import blender_process
group = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == 'win32'
         else {'start_new_session': True})
child = blender_process.popen([sys.executable, '-c', 'import time; time.sleep(120)'],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **group)
print(child.pid, flush=True)
sys.stdin.read()
"""


def _read_pid(parent) -> int:
    """The stand-in's pid from the parent's first line, with a deadline."""
    lines = []
    reader = threading.Thread(target=lambda: lines.append(parent.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout=30)
    if not lines or not lines[0].strip():
        parent.kill()  # ends the pipe, so the reader thread ends too
        pytest.fail("the parent process reported no child pid")
    return int(lines[0])


def _gone(process, seconds: float) -> bool:
    """True once the process has ended (a zombie has ended), within ``seconds``."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if process.status() == psutil.STATUS_ZOMBIE:
                return True
            process.wait(timeout=0.1)
            return True
        except psutil.TimeoutExpired:
            continue
        except psutil.NoSuchProcess:
            return True
    return False


@pytest.mark.skipif(sys.platform not in ('win32', 'linux'),
                    reason="macOS has no kernel mechanism; its guard has its own test (#640)")
def test_killing_the_worker_ends_its_blender():
    """#610: on a hard kill of the parent, the kernel ends the child."""
    # psutil's folder too: the base Python is not the venv's, and blender_process needs it (#640).
    paths = [ROOT / 'worker', ROOT, Path(psutil.__file__).parents[1]]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, paths)))
    parent = subprocess.Popen([PYTHON, '-c', PARENT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env=env, text=True)
    child = None
    try:
        child = psutil.Process(_read_pid(parent))  # holds the identity, not just the pid
        assert child.is_running()
        parent.kill()
        parent.wait(timeout=10)

        assert _gone(child, seconds=10)
    finally:
        if child is not None:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        parent.kill()
        parent.communicate()
