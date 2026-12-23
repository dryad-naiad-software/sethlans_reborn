# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker that dies hard takes its children with it through the guard (#640).

Real processes: a stand-in worker, stand-in children and the real guard
(``run_worker.py --child-guard``). On a Mac nothing is patched; elsewhere the
stand-in sets the guard's platform.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[3]
STAND_IN = Path(__file__).with_name('_child_guard_stand_in.py')
# Not the venv's redirector on Windows: the pid started must be the Python that runs.
PYTHON = getattr(sys, '_base_executable', None) or sys.executable
# The base Python finds psutil through this; the guard inherits it.
PATHS = [ROOT / 'worker', ROOT, Path(psutil.__file__).parents[1]]


def _ended(process, seconds: float) -> bool:
    """True once the process has ended (a zombie has ended), within ``seconds``."""
    deadline = time.monotonic() + seconds
    while _runs(process):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _runs(process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


@pytest.fixture
def stand_in():
    """Start the stand-in worker in a mode; it and everything it reported is killed afterwards."""
    started, processes = [], []

    def start(mode):
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, PATHS)))
        worker = subprocess.Popen([PYTHON, str(STAND_IN), mode], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, env=env, text=True)
        started.append(worker)
        lines = []
        reader = threading.Thread(target=lambda: lines.append(worker.stdout.readline()), daemon=True)
        reader.start()
        reader.join(timeout=30)
        if not lines or not lines[0].strip():
            worker.kill()  # ends the pipe, so the reader thread ends too
            pytest.fail("the stand-in worker reported nothing")
        found = {}
        for name, pid in json.loads(lines[0]).items():
            try:
                found[name] = psutil.Process(pid)  # holds the identity, not just the pid
                processes.append(found[name])
            except psutil.NoSuchProcess:
                found[name] = None  # ended already
        return worker, found

    yield start
    for process in processes:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    for worker in started:
        worker.kill()
        worker.communicate()


def test_killing_the_worker_ends_the_children_it_added_and_the_guard(stand_in):
    """#640: also what is below a child; a child that was not added lives on."""
    worker, found = stand_in('plain')
    assert all(_runs(process) for process in found.values())
    worker.kill()
    worker.wait(timeout=10)

    for name in ('parent', 'grandchild', 'first', 'guard'):
        assert _ended(found[name], 10), name
    assert _runs(found['unrelated'])


def test_a_replaced_guard_kills_nothing_while_the_worker_lives(stand_in):
    """#640: suspended with a full pipe, replaced and continued; the new guard covers every child."""
    worker, found = stand_in('replace')
    added = ('parent', 'grandchild', 'first', 'second')
    assert found['old_guard'] is None or _ended(found['old_guard'], 10)
    assert all(_runs(found[name]) for name in added)
    worker.kill()
    worker.wait(timeout=10)

    for name in added + ('guard',):
        assert _ended(found[name], 10), name


def test_after_a_normal_end_the_guard_ends_and_kills_nothing(stand_in):
    """#640: the added children have ended by then; the guard finds nothing and leaves."""
    worker, found = stand_in('normal')
    worker.stdin.close()  # the stand-in reads to the end and exits

    assert worker.wait(timeout=10) == 0
    assert _ended(found['guard'], 10)
    assert _runs(found['unrelated'])


def test_the_guard_runs_nothing_of_the_workers_start():
    """#640: ``run_worker --child-guard`` imports neither the agent nor what its start does."""
    env = dict(os.environ, PYTHONPATH=str(Path(psutil.__file__).parents[1]))
    done = subprocess.run([PYTHON, '-X', 'importtime', str(ROOT / 'worker' / 'run_worker.py'), '--child-guard'],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=30)
    imported = {line.rsplit('|', 1)[1].strip() for line in done.stderr.splitlines() if '|' in line}

    assert done.returncode == 0
    ours = {name for name in imported if name.startswith(('sethlans_worker_agent', 'shared'))}
    assert ours == {'sethlans_worker_agent', 'sethlans_worker_agent.child_guard_main',
                    'shared', 'shared.process_mark', 'shared.processes_below'}
