# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #627: a finished zombie counts as gone without a Job Object; one with a thread at work does not."""
import psutil
import pytest

from sethlans_worker_agent.unreal_executor import orphans, process_wait

from tests._unreal_system import LINUX, pin_system

from ._process_runner_world import World
from ._runner_fakes import Clock, FakePs


class _Ps(FakePs):
    """A killed process nobody reaps: ``status``/``threads`` are a value or the error psutil raises."""

    def __init__(self, status=psutil.STATUS_ZOMBIE, threads=1, pid=7):
        super().__init__(pid)
        self._status, self._threads = status, threads

    @staticmethod
    def _answer(value):
        if isinstance(value, type):
            raise value(7)
        return value

    def status(self):
        return self._answer(self._status)

    def num_threads(self):
        return self._answer(self._threads)

    def wait(self, timeout=None):
        raise psutil.TimeoutExpired(timeout, self.pid)


@pytest.mark.parametrize('proc, macos, gone', [
    pytest.param(_Ps(), False, True, id='finished-zombie'),
    pytest.param(_Ps(threads=2), False, False, id='thread-still-at-work'),
    pytest.param(_Ps(threads=psutil.ZombieProcess), True, True, id='macos-zombie-count-refused'),
    pytest.param(_Ps(threads=psutil.AccessDenied), True, True, id='macos-zombie-count-denied'),
    pytest.param(_Ps(threads=psutil.AccessDenied), False, False, id='linux-count-unreadable'),
    pytest.param(_Ps(threads=psutil.ZombieProcess), False, False, id='linux-count-refused'),
    pytest.param(_Ps(threads=psutil.NoSuchProcess), False, True, id='vanished-while-counted'),
    pytest.param(_Ps(status=psutil.STATUS_SLEEPING), False, False, id='running'),
    pytest.param(_Ps(status=psutil.AccessDenied), False, False, id='status-unreadable'),
    pytest.param(_Ps(status=psutil.NoSuchProcess), False, True, id='vanished'),
])
def test_what_counts_as_gone(proc, macos, gone):
    """#627: the zombie rule."""
    assert process_wait.is_gone(proc, macos=macos) is gone


def test_the_wait_ends_at_once_for_a_zombie_nobody_reaps():
    """#627: ``psutil.wait_procs`` waited on the bare PID for the whole timeout."""
    assert process_wait.wait_gone([_Ps()], 30.0, clock=Clock(), sleep=lambda s: pytest.fail('waited')) == []


def test_the_wait_is_bounded_for_a_process_that_stays():
    """#627: the own wait loop keeps the exit timeout."""
    clock, stuck = Clock(), _Ps(threads=2)

    def sleep(seconds):
        clock.now += 10
    assert process_wait.wait_gone([stuck], 30.0, clock=clock, sleep=sleep) == [stuck] and clock.now == 130


def test_the_launched_root_is_never_waited_on(tmp_path):
    """#627: its exit status belongs to its ``Popen``; ``psutil`` would take it away."""
    world = World(tmp_path)
    world.root.is_running = lambda: True  # killed, not reaped: a zombie is still "running"
    world.root.wait = lambda timeout=None: pytest.fail('waited on the root')
    assert world.run(world.spec(timeout_s=10), windows=False, exit_wait_s=0).survivors == ()


def test_an_adopted_child_is_reaped():
    """#627: a worker that is PID 1 gets the orphans; nobody else takes their zombies away."""
    adopted = _Ps(status=psutil.STATUS_RUNNING)
    adopted.wait = lambda timeout=None: -9
    assert process_wait.is_gone(adopted)


def test_a_process_whose_pid_was_reused_is_gone():
    """#627: neither ``wait`` nor ``status`` may be asked: they would answer for the stranger."""
    reused = _Ps(status=psutil.STATUS_RUNNING)
    reused.alive = False
    reused.wait = lambda timeout=None: pytest.fail('waited on a stranger')
    assert process_wait.is_gone(reused)


def test_the_start_up_sweep_counts_a_zombie_as_gone(tmp_path, monkeypatch):
    """#627: the orphan sweep reported a killed process nobody reaps as a survivor."""
    zombie = _Ps()
    zombie._exe = '/opt/ue/zenserver'
    pin_system(monkeypatch, LINUX)
    zombie.kill = lambda: None  # still "running": only its status says it has ended
    monkeypatch.setattr(orphans.zen_private, 'is_farm_zenserver', lambda *args, **kwargs: True)
    monkeypatch.setattr(orphans.zen_private, 'owned_by_worker', lambda *args: True)
    monkeypatch.setattr(orphans, 'KILL_WAIT_SECONDS', 0)
    result = orphans.sweep(str(tmp_path), [], process_iter=lambda: [zombie])
    assert [pid for pid, _exe in result.killed] == [7] and result.survivors == ()
