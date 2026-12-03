# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader's child runner (Blender scenes SC-RD-2, test 6).

Every process, clock and memory probe is injected (``runner.Hooks``): no
real child starts and nothing sleeps. The real child's own behaviour is
``tests/integration/shared/test_scene_reader_child_process.py``'s.
"""
import json
import os
import subprocess
import threading

import pytest

from tests.unit.manager._scene_runner_fakes import GOOD_SCENE, Clock, FakeProc, _hooks, _kill, _read
from workers.services.scene_info import child_process, runner
from workers.services.scene_info.reply import BAD_REPLY, OUT_OF_MEMORY, TIMEOUT


def test_a_good_reply_is_the_checked_scene_info():
    """SC-RD-2, SC-RD-10: exit 0 with a scene reply gives ``ready`` values; the request goes to stdin."""
    proc = FakeProc(0, json.dumps(GOOD_SCENE).encode())
    result, calls = _read(proc)
    assert result.ok and result.info['scene_name'] == 'Shot' and result.error == ''
    assert json.loads(proc.stdin.written) == {
        'path': 'C:/x/scene.blend', 'kind': 'blend', 'blend_path': '', 'project_version': '4.5'}
    assert proc.stdin.closed
    assert calls == [('release', 'job')]  # no kill


@pytest.mark.parametrize('hook_kwargs, runs, reason', [
    ({'step': 61.0}, 10, TIMEOUT),
    ({'rss': child_process.MEMORY_LIMIT + 1}, 10, OUT_OF_MEMORY),
], ids=['timeout over 120 s', 'resident memory over 1 GiB'])
def test_a_limit_kills_the_tree(hook_kwargs, runs, reason):
    """SC-RD-2: the time and memory limits kill the child tree; the reason is the kill's, never the exit code's."""
    proc = FakeProc(0, json.dumps(GOOD_SCENE).encode(), runs=runs)
    result, calls = _read(proc, **hook_kwargs)
    assert (result.info, result.error) == (None, reason)
    assert ('kill', 4242) in calls and calls[-1] == ('release', 'job')


def test_output_over_1_mib_kills_the_tree():
    """SC-RD-2: stdout past 1 MiB stops the drain and kills the running child."""
    proc = FakeProc(0, b'x' * (runner.OUTPUT_LIMIT + 1), runs=10 ** 9)
    result, calls = _read(proc, step=0.0)
    assert result.error == runner.TOO_MUCH_OUTPUT
    assert ('kill', 4242) in calls


@pytest.mark.parametrize('stream', ['overflow', 'pipe held open'])
def test_a_child_that_already_exited_is_never_killed(stream, monkeypatch):
    """C23-1 / security M3: once the exit code is known the PID may be reused, so no tree kill."""
    if stream == 'overflow':
        proc = FakeProc(0, b'x' * (runner.OUTPUT_LIMIT + 1))
        expected = runner.TOO_MUCH_OUTPUT
    else:
        monkeypatch.setattr(runner, 'JOIN_SECONDS', 0.0)
        proc = FakeProc(0, stream=_NeverEnding())
        expected = BAD_REPLY
    result, calls = _read(proc)
    assert result.error == expected
    assert [call for call in calls if call[0] == 'kill'] == []


class _NeverEnding:
    """A stdout that a grandchild keeps open: ``read`` blocks until closed."""

    def __init__(self):
        self._closed = threading.Event()

    def read(self, size):
        self._closed.wait(5)
        raise ValueError('closed')

    def close(self):
        self._closed.set()


def test_an_unexpected_error_kills_the_running_child():
    """C23-2: any error after the spawn still kills a running child and releases the job."""
    def rss(p):
        raise RuntimeError('probe broke')
    proc = FakeProc(0, json.dumps(GOOD_SCENE).encode(), runs=10)
    result, calls = _read(proc, rss=rss)
    assert result.error == runner.UNEXPECTED
    assert calls == [('kill', 4242), ('release', 'job')]


def test_the_job_is_made_before_the_spawn_and_input_follows_the_assign():
    """Security M1 / C23-6: Job, spawn, assign, then stdin; the Job is released last."""
    events = []
    proc = FakeProc(0, json.dumps(GOOD_SCENE).encode())
    proc.stdin.write = lambda data: events.append('stdin')
    hooks = runner.Hooks(
        argv=lambda: ['child'], spawn=lambda argv: events.append('spawn') or proc,
        make_job=lambda: events.append('make_job') or ('job', True),
        assign=lambda job, p: events.append(('assign', job, p is proc)) or True,
        release=lambda job: events.append(('release', job)), rss=lambda p: 0,
        kill_tree=_kill(events), clock=Clock(1.0), poll_seconds=0.0)
    runner.read_scene('x', 'blend', hooks=hooks, slots=threading.BoundedSemaphore(2))
    assert events == ['make_job', 'spawn', ('assign', 'job', True), 'stdin', ('release', 'job')]


def test_no_job_means_no_child_is_started():
    """Security M1: the Job is made first; without it nothing starts."""
    hooks = runner.Hooks(argv=lambda: ['child'], spawn=None, make_job=lambda: (None, False))
    result = runner.read_scene('x', 'blend', hooks=hooks, slots=threading.BoundedSemaphore(2))
    assert result.error == runner.NOT_LIMITED


def test_a_reply_over_64_kib_is_read_in_full_without_blocking():
    """SC-RD-2: the reader thread drains a real pipe while the child still writes (no full-pipe stall)."""
    reply = dict(GOOD_SCENE, missing_files=[
        {'path': f'//tex/{index:04d}_' + 'p' * 900, 'kind': 'image', 'reason': 'not in the zip'}
        for index in range(200)])
    data = json.dumps(reply).encode()
    assert len(data) > 128 * 1024
    read_end, write_end = os.pipe()

    def write():
        with os.fdopen(write_end, 'wb') as handle:
            handle.write(data)  # blocks past the pipe buffer unless someone reads

    writer = threading.Thread(target=write)
    writer.start()

    class PipeProc(FakeProc):
        def wait(self, timeout=None):
            writer.join(5)
            if writer.is_alive():
                raise subprocess.TimeoutExpired('child', timeout)
            return 0

    proc = PipeProc(stream=os.fdopen(read_end, 'rb'))
    result, _ = _read(proc)
    writer.join(5)
    assert result.ok and len(result.info['missing_files']) == 200


@pytest.mark.parametrize('code, stdout, reason', [
    (0, b'{not json', BAD_REPLY),
    (0, b'[' * 100_000 + b']' * 100_000, BAD_REPLY),
    (0, b'"text"', BAD_REPLY),
    (2, json.dumps({'error': 'unreadable .blend: no DNA1'}).encode(),
     'the scene could not be read: unreadable .blend: no DNA1'),
    (1, json.dumps(GOOD_SCENE).encode(), BAD_REPLY),
    (-9, b'', BAD_REPLY),
], ids=['bad JSON', 'RecursionError', 'not an object', 'exit 2 with an error', 'exit 1', 'killed'])
def test_a_bad_reply_or_exit_is_failed(code, stdout, reason):
    """SC-RD-10: bad JSON, deep nesting, a non-object and any other exit code give ``failed`` with the reason."""
    result, _ = _read(FakeProc(code, stdout))
    assert (result.info, result.error) == (None, reason)


def test_exit_3_is_the_memory_reason():
    """SC-RD-2: the child's ``MemoryError`` (exit 3) gives the 1 GiB reason; stdout is not used."""
    result, _ = _read(FakeProc(3, json.dumps(GOOD_SCENE).encode()))
    assert (result.info, result.error) == (None, OUT_OF_MEMORY)


def test_the_child_s_own_deadline_gives_the_timeout_reason():
    """SC-RD-2: the child's own 120 s deadline (exit 2) reads as the parent's timeout reason."""
    result, _ = _read(FakeProc(2, json.dumps({'error': TIMEOUT}).encode()))
    assert result.error == TIMEOUT


def test_a_child_that_cannot_be_limited_is_killed_and_not_used():
    """SC-RD-2, security M1: a failed assign kills the child before any input; the read is failed."""
    proc = FakeProc(0, json.dumps(GOOD_SCENE).encode(), runs=10 ** 9)
    result, calls = _read(proc, limited=False)
    assert result.error == runner.NOT_LIMITED
    assert calls == [('kill', 4242), ('release', 'job')] and proc.stdin.written == b''


def test_a_child_that_cannot_start_is_failed_not_raised():
    """SC-RD-2: a failed read is never a 500, and its reason names no path."""
    def spawn(argv):
        raise FileNotFoundError(2, 'No such file', 'C:/secret/python.exe')
    hooks = runner.Hooks(argv=lambda: ['x'], spawn=spawn, make_job=lambda: (None, True))
    result = runner.read_scene('C:/x/scene.blend', 'blend', hooks=hooks, slots=threading.BoundedSemaphore(2))
    assert result.error == runner.NOT_STARTED and 'secret' not in result.error


class _BusySlots:
    def __init__(self):
        self.timeout = None

    def acquire(self, timeout=None):
        self.timeout = timeout
        return False


def test_a_read_waiting_over_30_s_is_busy():
    """SC-RD-2: a third read that waits 30 s for one of the two slots fails as busy and starts nothing."""
    slots = _BusySlots()
    result = runner.read_scene('x', 'blend', hooks=runner.Hooks(spawn=None), slots=slots)
    assert (result.info, result.error) == (None, runner.BUSY)
    assert slots.timeout == runner.SLOT_WAIT_SECONDS == 30.0


def test_two_reads_hold_the_two_slots():
    """SC-RD-2: ``BoundedSemaphore(2)``: with two reads running, a third gets no slot."""
    assert runner.READ_SLOTS._initial_value == 2
    slots = threading.BoundedSemaphore(2)
    assert slots.acquire(timeout=0) and slots.acquire(timeout=0)
    result = runner.read_scene('x', 'blend', hooks=runner.Hooks(spawn=None), slots=slots, slot_wait=0)
    assert result.error == runner.BUSY


@pytest.mark.parametrize('hook_kwargs, reason', [
    ({'rss': child_process.MEMORY_LIMIT + 1, 'step': 0.0}, OUT_OF_MEMORY),
    ({'step': 61.0}, TIMEOUT),
], ids=['resident memory over 1 GiB', 'over 120 s'])
def test_the_watch_holds_on_macos_without_a_job_object(monkeypatch, hook_kwargs, reason):
    """Owner decision M2: a macOS child may run without RLIMIT_AS; the parent's watch and 120 s still kill it."""
    from types import SimpleNamespace
    monkeypatch.setattr(child_process, 'sys', SimpleNamespace(platform='darwin'))
    calls = []
    proc = FakeProc(0, json.dumps(GOOD_SCENE).encode(), runs=10 ** 9)
    hooks = runner.Hooks(**{**_hooks(proc, calls=calls, **hook_kwargs).__dict__,
                            'make_job': child_process.make_job, 'assign': child_process.assign_job})
    result = runner.read_scene('x', 'blend', hooks=hooks, slots=threading.BoundedSemaphore(2))
    assert (result.info, result.error) == (None, reason)
    assert calls == [('kill', 4242), ('release', None)]


def test_the_default_hooks_are_the_real_job_and_spawn_functions():
    """Security M1, M6: a real read uses the Job-first functions and the minimal-env spawn."""
    hooks = runner.Hooks()
    assert (hooks.make_job, hooks.assign, hooks.spawn) == (
        child_process.make_job, child_process.assign_job, child_process.spawn)
