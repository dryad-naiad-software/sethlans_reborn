# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
UL-PROC-1, UL-PROC-2, UL-HANG-1, UL-MEM-3: a stand-in "editor" with children in process groups of their own, one
of them started twice removed, run by the real process runner on Linux.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import (
    command, orphans, process_runner, process_session, runner_state, runner_types, user_state)

from ._children import alive, wait_until
from ._linux_engine import (
    CRASH_REPORTER, EDITOR, EDITOR_CODE, IDLE, SHADER_WORKER, engine, python_env, stand_in_rules)

pytestmark = pytest.mark.skipif(not os.path.exists('/proc/self/status'),
                                reason='needs the parent-death signal and /proc')

ROOT = Path(__file__).resolve().parents[4]
NAMES = {EDITOR, SHADER_WORKER, CRASH_REPORTER}


def make_spec(cache: Path, binaries: Path, **values) -> runner_types.RunSpec:
    job = cache / 'j' / '1-a'
    job.mkdir(parents=True, exist_ok=True)
    profile = str(cache / 'ueprofile')
    args = (str(binaries / EDITOR), '-c', EDITOR_CODE, str(job / 'ue.log'), str(job / 'frame.txt'), str(cache))
    launch = command.UeLaunch(phase='render', pilot=False, args=args, cwd=str(cache), profile=profile,
                              env=dict(python_env(), **user_state.isolation_env(profile)))
    wanted = dict(timeout_s=60, hang_s=900, quit_grace_s=60, log_max_bytes=1 << 20, log_flood_bytes_per_min=1 << 20)
    return runner_types.RunSpec(launch=launch, log_path=job / 'ue.log', stdout_path=job / 'out.txt',
                                ledger_path=job / orphans.LEDGER_NAME, **dict(wanted, **values))


@pytest.fixture(autouse=True)
def _stand_ins(monkeypatch):
    stand_in_rules(monkeypatch)


@pytest.fixture
def cache(tmp_path):
    """Beside the engine, not around it: a command line with the engine's path must not name the farm's cache."""
    (tmp_path / 'cache').mkdir()
    return tmp_path / 'cache'


def _name(proc) -> str:
    return os.path.basename(proc.exe())


@pytest.fixture
def found():
    """Every process a test has seen, by name; ended afterwards whatever happened."""
    procs = {}
    yield procs
    for proc in procs.values():
        try:
            proc.kill()
        except psutil.Error:
            pass


def _look(found) -> bool:
    for pid in process_session.live_pids():
        try:
            proc = psutil.Process(pid)
            found[_name(proc)] = proc
        except (psutil.Error, OSError):
            continue
    return NAMES <= set(found)


def test_the_whole_session_is_seen_and_ended(tmp_path, cache, found):
    """UL-PROC-1, UL-MEM-3: members, no new rights for the program, RAM figures, and nothing left at the end."""
    rights, ticks = [], []

    def tick_check():
        if not _look(found):
            return None
        rights.append('NoNewPrivs:\t1' in Path(f'/proc/{found[EDITOR].pid}/status').read_text())
        ticks.append(1)
        return 'seen' if len(ticks) == 3 else None  # a sum of the RAM comes one tick later
    outcome = process_runner.run(make_spec(cache, engine(tmp_path / 'ue', *NAMES), tick_check=tick_check),
                                 process_runner.RunnerRegistry())
    assert (outcome.reason, outcome.survivors, outcome.shader_workers) == ('local_conflict', (), True)
    assert all(rights) and not any(alive(proc.pid) for proc in found.values())
    assert outcome.ram.ws_mb and outcome.ram.commit_mb >= outcome.ram.process_commit_mb >= 1
    assert process_session.live_pids() == frozenset()


def test_a_silent_idle_editor_is_ended_as_hanging(tmp_path, cache, found, monkeypatch):
    """UL-HANG-1: by the no-progress rule; its waiting children go with it."""
    monkeypatch.setattr(runner_state, 'HANG_CPU_WINDOW_SECONDS', 1.0)

    def tick_check():
        _look(found)
    outcome = process_runner.run(
        make_spec(cache, engine(tmp_path / 'ue', *NAMES), hang_s=15, tick_check=tick_check),
        process_runner.RunnerRegistry())
    assert (outcome.reason, outcome.survivors) == ('hang', ())
    assert NAMES <= set(found) and not any(alive(proc.pid) for proc in found.values())


WORKER = '''
import sys
from pathlib import Path
import pytest
from sethlans_worker_agent.unreal_executor import process_runner
from tests.integration.worker.unreal_launch.test_linux_editor_real import make_spec, stand_in_rules
stand_in_rules(pytest.MonkeyPatch())
process_runner.run(make_spec(Path(sys.argv[1]), Path(sys.argv[2])), process_runner.RunnerRegistry())
'''


def test_a_killed_worker_takes_its_editor_and_the_next_start_removes_the_rest(tmp_path, cache, found):
    """UL-PROC-2: the kernel ends the editor; the sweep ends its children and leaves the same program of others."""
    binaries = engine(tmp_path / 'ue', *NAMES)
    ledger = cache / 'j' / '1-a' / orphans.LEDGER_NAME
    paths = os.pathsep.join([str(ROOT / 'worker'), str(ROOT), *filter(None, sys.path)])
    worker = subprocess.Popen([sys.executable, '-c', WORKER, str(cache), str(binaries)], cwd=str(ROOT),
                              env=dict(os.environ, PYTHONPATH=paths), stdin=subprocess.DEVNULL)
    users = subprocess.Popen([str(binaries / SHADER_WORKER), '-c', IDLE], env=python_env(),
                             start_new_session=True)

    def noted():
        try:
            entries = json.loads(ledger.read_text())['procs']
        except (OSError, ValueError):
            return False
        return NAMES <= {os.path.basename(entry['exe']) for entry in entries} and entries
    try:
        assert wait_until(noted, timeout=60), "the ledger never held all three programs"
        for entry in noted():
            try:
                found[os.path.basename(entry['exe'])] = psutil.Process(entry['pid'])
            except psutil.NoSuchProcess:
                continue  # the process between the editor and the crash reporter
        worker.kill()
        worker.wait(30)
        assert wait_until(lambda: not alive(found[EDITOR].pid))
        assert alive(found[SHADER_WORKER].pid) and alive(found[CRASH_REPORTER].pid)

        result = orphans.sweep(str(cache), [str(tmp_path / 'ue')])

        assert result.survivors == () and not any(alive(proc.pid) for proc in found.values())
        assert users.poll() is None
    finally:
        for proc in (worker, users):
            proc.kill()
            proc.wait(30)
