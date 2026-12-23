# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker's side of the macOS child guard (#640): what it tells the guard, and when it replaces one."""
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent import agent_caddy, blender_process, child_guard
from shared.process_mark import ProcessGone, StartMark

WORKER_DIR = Path(child_guard.__file__).resolve().parents[1]


class FakeGuard:
    """Holds its own copy of the read end, as the real guard does."""

    def __init__(self, farm, command, stdin, **kwargs):
        self.farm, self.command, self.kwargs = farm, command, kwargs
        self.read_fd, self.ends, self.killed = os.dup(stdin), True, False

    def kill(self):
        self.killed = True

    def wait(self, timeout):
        assert timeout == 2.0
        if not self.ends:
            raise subprocess.TimeoutExpired('guard', timeout)
        self.farm.events.append('ended')
        self.stop_reading()

    def stop_reading(self):
        if self.read_fd is not None:
            os.close(self.read_fd)
            self.read_fd = None

    def told(self):
        return [json.loads(line)['pid'] for line in os.read(self.read_fd, 65536).split(b'\n') if line.strip()]


class FakeFarm:
    """Fake children by PID, fake guards, and what happened in which order."""

    def __init__(self):
        self.guards, self.events, self.marks, self.parents = [], [], {}, {}
        self.start_error, self.popen = None, None
        self.real_close = os.close

    def start_mark(self, pid):
        self.events.append(('mark', pid))
        mark = self.marks.get(pid, ProcessGone(pid))
        if isinstance(mark, Exception):
            raise mark
        return mark

    def start(self, command, **kwargs):
        if self.start_error:
            raise self.start_error
        self.guards.append(FakeGuard(self, command, **kwargs))
        return self.guards[-1]

    def close(self, fd):
        self.events.append(('close', fd))
        self.real_close(fd)

    def process(self, pid):
        self.events.append(('parent', pid))
        return SimpleNamespace(ppid=lambda: self.parents.get(pid, os.getpid()))

    def add(self, pid):
        self.marks.setdefault(pid, StartMark(float(pid)))
        child_guard.add(SimpleNamespace(pid=pid))


@pytest.fixture
def farm(mocker, monkeypatch):
    """The guard turned on, with fake guards and fake children over real pipes."""
    for name, value in (('PLATFORM', 'darwin'), ('_guard', None), ('_write_fd', None),
                        ('_children', {}), ('_stuck', [])):
        monkeypatch.setattr(child_guard, name, value)
    farm = FakeFarm()
    mocker.patch.object(child_guard.process_mark, 'start_mark', side_effect=farm.start_mark)
    mocker.patch.object(child_guard.psutil, 'Process', side_effect=farm.process)
    farm.popen = mocker.patch.object(child_guard.subprocess, 'Popen', side_effect=farm.start)
    mocker.patch.object(child_guard.os, 'close', side_effect=farm.close)
    yield farm
    for _guard, write_fd in child_guard._stuck:
        farm.real_close(write_fd)
    if child_guard._write_fd is not None:
        farm.real_close(child_guard._write_fd)
    for guard in farm.guards:
        guard.stop_reading()


@pytest.mark.parametrize('frozen', [False, True])
def test_one_guard_is_started_and_told_of_each_child(farm, monkeypatch, frozen):
    """#640: one guard, its own session, no Sethlans variable in its environment, one line per child."""
    monkeypatch.setattr(child_guard.sys, 'frozen', frozen, raising=False)
    monkeypatch.setenv('SETHLANS_PROXY_SECRET', 'secret')
    farm.add(11)
    assert farm.events[:2] == [('mark', 11), ('parent', 11)]  # else the mark could be a later process's
    farm.add(12)

    guard, = farm.guards
    program = [child_guard.sys.executable] + ([] if frozen else [str(WORKER_DIR / 'run_worker.py')])
    assert guard.command == program + ['--child-guard']
    assert guard.kwargs['start_new_session'] is True and guard.kwargs['stdout'] == subprocess.DEVNULL
    assert 'stderr' not in guard.kwargs
    assert not [key for key in guard.kwargs['env'] if key.startswith('SETHLANS_')]
    assert 'PATH' in guard.kwargs['env']
    assert guard.told() == [11, 12]
    assert os.get_blocking(child_guard._write_fd) is False


def _break(guard):
    guard.stop_reading()


def _fill(_guard):
    for size in (4096, 512, 64, 8, 1):
        try:
            while os.write(child_guard._write_fd, b'\n' * size):
                pass
        except OSError:
            pass


@pytest.mark.parametrize('lose', [_break, _fill])
def test_a_lost_guard_is_ended_before_its_pipe_is_closed_and_one_new_one_is_told(farm, lose):
    """#640: a broken or full pipe gives one new guard with the running children; the old one ends first."""
    farm.add(11)
    farm.add(12)
    old_write_fd = child_guard._write_fd
    lose(farm.guards[0])
    del farm.marks[12]  # it has ended
    farm.events.clear()
    farm.add(13)

    old, new = farm.guards
    assert old.killed and new.told() == [11, 13]
    assert farm.events.index('ended') < farm.events.index(('close', old_write_fd))


def test_a_guard_not_seen_to_end_keeps_its_write_end(farm):
    """#640: an end-of-file would have a live guard kill the children of a live worker."""
    farm.add(11)
    old_write_fd = child_guard._write_fd
    farm.guards[0].ends = False
    _fill(farm.guards[0])
    farm.events.clear()
    farm.add(12)

    assert ('close', old_write_fd) not in farm.events
    assert child_guard._stuck == [(farm.guards[0], old_write_fd)]
    assert farm.guards[1].told() == [11, 12]


@pytest.mark.parametrize('had_guard', [False, True])
def test_no_new_guard_gives_one_warning_and_the_next_child_tries_again(farm, caplog, had_guard):
    """#640: ``add`` never raises; without a guard one warning, and no try until the next child."""
    if had_guard:
        farm.add(10)
        _break(farm.guards[0])
    farm.start_error = OSError('no more processes')
    farm.popen.reset_mock()
    farm.add(11)

    assert farm.popen.call_count == 1
    assert [r.levelname for r in caplog.records] == ['WARNING']
    assert 'will not be ended automatically' in caplog.text
    farm.start_error = None
    farm.add(12)
    assert farm.guards[-1].told() == ([10, 11, 12] if had_guard else [11, 12])


@pytest.mark.parametrize('case, warned', [('gone', False), ('not ours', False), ('vanished', False), ('doubt', True)])
def test_nothing_is_written_for_a_child_that_cannot_be_shown_to_be_ours(farm, caplog, case, warned):
    """#640: only a live process whose parent is the worker itself is written down."""
    if case != 'gone':
        farm.marks[11] = PermissionError('denied') if case == 'doubt' else StartMark(1.0)
    farm.parents[11] = os.getpid() + 1  # someone else's child; pytest itself can be PID 1
    if case == 'vanished':
        child_guard.psutil.Process.side_effect = psutil.NoSuchProcess(11)
    child_guard.add(SimpleNamespace(pid=11))

    assert farm.guards == []
    assert bool(caplog.records) is warned


@pytest.mark.parametrize('platform', ['win32', 'linux'])
def test_windows_and_linux_start_no_guard(farm, monkeypatch, platform):
    """#640: macOS only."""
    monkeypatch.setattr(child_guard, 'PLATFORM', platform)
    farm.add(11)

    farm.popen.assert_not_called()
    child_guard.process_mark.start_mark.assert_not_called()


def test_every_blender_is_handed_to_the_guard(mocker):
    """#640: jobs, benchmarks, thumbnails and detection all start Blender through ``popen``."""
    mocker.patch.object(blender_process, 'PLATFORM', 'darwin')
    started = mocker.patch.object(blender_process.subprocess, 'Popen').return_value
    add = mocker.patch.object(child_guard, 'add')
    blender_process.popen(['blender'])

    add.assert_called_once_with(started)


def test_every_caddy_of_the_worker_is_handed_to_the_guard(mocker, tmp_path):
    """#640: through ``on_spawn``, so that a restart by the watchdog counts too."""
    add = mocker.patch.object(child_guard, 'add')
    mocker.patch.object(agent_caddy, 'get_identity_dir', return_value=str(tmp_path))
    supervisor = mocker.patch.object(agent_caddy, 'CaddySupervisor')
    agent_caddy.build_caddy_supervisor(tmp_path / 'cert', tmp_path / 'key')

    assert supervisor.call_args.kwargs['on_spawn'] is add
