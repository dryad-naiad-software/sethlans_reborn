# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
An Unreal job that ends early on Linux, with a real worker process and real stand-ins for Unreal's programs.

The worker (``_early_end_worker``) runs an "editor" with a shader compiler in a process group of its own, a crash
reporter whose parent has ended, and a cache server (Zen) from the copy in the farm's profile.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.project_archive import owner_lock
from sethlans_worker_agent.project_archive.cache_root import PreparedCacheDir
from sethlans_worker_agent.unreal_executor import orphans, startup_recovery
from sethlans_worker_agent.utils.process_scan import fresh_processes
from shared import owner_only_acl
from tests._unreal_worker_state import unreal_runtime_reset  # noqa: F401 (used by name)

from ._children import wait_until
from ._early_end_worker import INSTALLED_ZEN, ZEN
from ._linux_engine import CRASH_REPORTER, EDITOR, IDLE, SHADER_WORKER, engine, python_env, stand_in_rules

pytestmark = [pytest.mark.skipif(not os.path.exists('/proc/self/status'),
                                 reason='needs the parent-death signal and /proc'),
              pytest.mark.usefixtures('unreal_runtime_reset')]

REPO = Path(__file__).resolve().parents[4]
PROGRAMS = sorted([EDITOR, SHADER_WORKER, CRASH_REPORTER, ZEN])


class World:
    """One stand-in worker and every process that runs from this test's own engine or its copy of Zen."""

    def __init__(self, tmp_path):
        tmp_path = Path(os.path.realpath(tmp_path))  # the paths are compared with those of the running images
        self.root, self.cache = tmp_path / 'ue', tmp_path / 'cache'
        self.canceled, self.report, self.output = tmp_path / 'canceled', tmp_path / 'report', tmp_path / 'worker.txt'
        self.binaries = engine(self.root, *PROGRAMS)
        owner_only_acl.create_owner_only_dir(self.cache)
        installed = self.cache / INSTALLED_ZEN
        installed.parent.mkdir(parents=True)
        shutil.copy(self.binaries / ZEN, installed)
        self.folders = tuple(os.path.realpath(folder) + os.sep for folder in (self.binaries, installed.parent))
        self.worker = self.users_zen = None

    def start_worker(self):
        paths = os.pathsep.join([str(REPO / 'worker'), str(REPO), *filter(None, sys.path)])
        command = [sys.executable, '-m', 'tests.integration.worker.unreal_launch._early_end_worker',
                   *map(str, (self.cache, self.root, self.canceled, self.report))]
        with open(self.output, 'wb') as output:
            self.worker = subprocess.Popen(command, cwd=str(REPO), env=dict(os.environ, PYTHONPATH=paths),
                                           stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        assert self.wait(lambda: self.worker.poll() is not None or self.names() == PROGRAMS, 60), self.state()
        assert self.worker.poll() is None, self.state()

    def start_users_zen(self, data_dir):
        """The same program as the farm's, with a data folder of the user."""
        self.users_zen = subprocess.Popen([str(self.binaries / ZEN), '-c', IDLE, '--data-dir', str(data_dir)],
                                          env=python_env(), stdin=subprocess.DEVNULL, start_new_session=True)

    def running(self):
        """Told by the image's full path, so nobody else's process is ever in it. A finished one does not count."""
        found = []
        for proc in fresh_processes():
            try:
                if (proc.exe() or '').startswith(self.folders) and proc.status() != psutil.STATUS_ZOMBIE:
                    found.append(proc)
            except (psutil.Error, OSError):
                continue
        return found

    def names(self):
        """The programs that run, without the user's Zen."""
        users, names = getattr(self.users_zen, 'pid', None), []
        for proc in self.running():
            try:
                names += [os.path.basename(proc.exe())] if proc.pid != users else []
            except (psutil.Error, OSError):
                continue
        return sorted(names)

    @staticmethod
    def wait(condition, seconds=10.0):
        return wait_until(condition, timeout=seconds, interval=0.05)

    def state(self):
        """For a failure: the processes that run and what the worker wrote."""
        lines = [f"worker: exit code {self.worker.poll()}" if self.worker is not None else 'no worker']
        for proc in self.running():
            try:
                lines.append(f"{proc.pid} (parent {proc.ppid()}, session {os.getsid(proc.pid)}, {proc.status()}) "
                             f"{proc.exe()}")
            except (psutil.Error, OSError):
                lines.append(f"{proc.pid} (just ended)")
        text = self.output.read_text(errors='replace')[-3000:] if self.output.exists() else ''
        return '\n'.join(['', *lines, '--- output of the worker ---', text])

    def close(self):
        if self.worker is not None:
            self.worker.kill()
            self.worker.wait(30)

        def none_left():
            left = self.running()
            for proc in left:
                try:
                    proc.kill()
                except psutil.Error:
                    pass
            return not left
        ended = self.wait(none_left)
        if self.users_zen is not None:
            self.users_zen.kill()
            self.users_zen.wait(30)
        assert ended, self.state()


@pytest.fixture
def world(tmp_path, monkeypatch):
    stand_in_rules(monkeypatch)
    world = World(tmp_path)
    try:
        yield world
    finally:
        world.close()


@pytest.mark.parametrize('reason', ['canceled', 'shutdown'])
def test_a_stopped_job_leaves_nothing_of_its_session(world, reason):
    """#627, #641: canceled at the manager, or the worker asked to stop; nothing of the session is left, only the
    farm's Zen in it is spared. The user's Zen, the same program from the engine's folder, is not touched."""
    world.start_worker()
    world.start_users_zen(world.cache.parent / 'users' / 'zen')

    if reason == 'canceled':
        world.canceled.touch()
    else:
        world.worker.send_signal(signal.SIGTERM)

    assert world.wait(lambda: world.report.exists() or world.worker.poll() is not None, 20), world.state()
    assert world.report.exists(), world.state()
    assert json.loads(world.report.read_text()) == {'reason': reason, 'survivors': []}, world.state()
    assert world.names() == [ZEN], world.state()  # at once: the worker reports only after they are gone
    assert world.users_zen.poll() is None, world.state()
    assert world.worker.wait(20) == 0, world.state()


def test_the_start_after_a_killed_worker_ends_what_it_left(world, monkeypatch):
    """UL-PROC-2, UL-ZEN-2: by the start-up recovery, the farm's Zen too; the user's Zen is not touched."""
    world.start_worker()
    world.start_users_zen(world.cache.parent / 'users' / 'zen')
    ledger = world.cache / 'j' / '1-a' / orphans.LEDGER_NAME
    assert world.wait(lambda: set(PROGRAMS) <= {os.path.basename(str(entry.get('exe'))) for entry in
                                                orphans.read_ledgers(world.cache)}), f"{ledger}{world.state()}"
    world.worker.kill()
    world.worker.wait(30)
    assert world.wait(lambda: EDITOR not in world.names()), world.state()  # the kernel ends the editor
    assert world.names() == sorted([SHADER_WORKER, CRASH_REPORTER, ZEN]), world.state()

    # The next start: the lock is free although helpers of the dead worker still run.
    assert owner_lock.acquire_for_process(world.cache), world.state()
    monkeypatch.setattr(config_unreal, 'ENABLED', True)
    runtime = startup_recovery.runtime
    monkeypatch.setattr(runtime, 'prepared_cache_dir', lambda: PreparedCacheDir(world.cache, content_trusted=True))
    monkeypatch.setattr(runtime, 'static_reason', lambda: '')
    monkeypatch.setattr(runtime, 'installs', lambda: (SimpleNamespace(root=world.root),))
    monkeypatch.setattr(startup_recovery, '_step_1b', lambda cache_dir: None)  # the profile: after the clean-up
    startup_recovery.run_once()

    assert startup_recovery.ready(), world.state()
    assert world.names() == [], world.state()
    assert world.users_zen.poll() is None, world.state()
