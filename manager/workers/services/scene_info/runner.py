# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One scene read in a sandboxed child process (Blender scenes SC-RD-1,
SC-RD-2, SC-RD-10).

:func:`read_scene` runs ``run_manager.py --read-scene`` (or the frozen
manager with that flag) on a stored or uploaded scene file:

* at most two reads at a time (:data:`READ_SLOTS`, a process-wide
  ``BoundedSemaphore(2)``); a read that waits more than 30 s for a slot
  fails as "busy", so the Waitress pool is never filled with reads;
* stdin gets one JSON request ``{"path", "kind", "blend_path"}`` (plus
  ``"project_version"`` when known) and is closed; stderr is discarded;
  a reader thread drains stdout into a buffer capped at 1 MiB, so a large
  reply never blocks on a full pipe;
* the child is killed, with its children, after 120 s, at 1 GiB of
  resident memory (polled every 0.5 s, the psutil backstop) or past 1 MiB
  of output; on Windows it runs in a Job Object with a 1 GiB process
  memory limit and kill-on-close, made before the child starts; the child
  is put in it before it gets any input, and a child that cannot be put
  there is killed and its read failed (security review M1). The watch and
  the 120 s limit apply on every OS (macOS may have no ``RLIMIT_AS``);
* only a child that has not been reaped is ever killed, so a reused PID
  is never touched (C23-1), and a child still running when the read
  ends for any reason is killed (C23-2);
* the exit code and the reply are checked together (:mod:`.reply`). A
  child this module killed gets the reason it was killed for, never one
  from its exit code (a Job Object kill exits with 0).

A read never raises: every failure is a :class:`ReadResult` with a reason
that names no path. The read never runs inside a transaction or under a
row lock (SC-AS-3); the caller makes sure of that. The process, clock and
memory probes are injectable (:class:`Hooks`) so the tests never sleep.
"""
import json
import logging
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from shared.blend_reader.limits import READ_SECONDS

from . import child_process
from .reply import BAD_REPLY, COULD_NOT_READ, OUT_OF_MEMORY, TIMEOUT, check_reply

logger = logging.getLogger(__name__)

READ_SLOTS = threading.BoundedSemaphore(2)
SLOT_WAIT_SECONDS = 30.0
TIMEOUT_SECONDS = float(READ_SECONDS)
MEMORY_LIMIT = child_process.MEMORY_LIMIT
OUTPUT_LIMIT = 1024 * 1024
POLL_SECONDS = 0.5
JOIN_SECONDS = 5.0
CHUNK = 64 * 1024

BUSY = "The manager is busy reading other scenes; read it again later."
TOO_MUCH_OUTPUT = COULD_NOT_READ + "the reader's reply was larger than 1 MiB"
NOT_LIMITED = COULD_NOT_READ + "the reader's memory limit could not be set"
NOT_STARTED = COULD_NOT_READ + "the reader could not be started"
UNEXPECTED = COULD_NOT_READ + "unexpected error"


@dataclass(frozen=True)
class ReadResult:
    """A scene read: ``info`` (the checked ``scene_info``) or ``error`` (the reason)."""
    info: Optional[dict]
    error: str = ''

    @property
    def ok(self) -> bool:
        return self.info is not None


@dataclass(frozen=True)
class Hooks:
    """The operating-system side of a read; tests replace any of it."""
    argv: Callable = child_process.child_argv
    spawn: Callable = child_process.spawn
    make_job: Callable = child_process.make_job
    assign: Callable = child_process.assign_job
    release: Callable = child_process.release_job
    rss: Callable = child_process.resident_bytes
    kill_tree: Callable = child_process.kill_tree
    clock: Callable[[], float] = time.monotonic
    poll_seconds: float = POLL_SECONDS


class _Drain(threading.Thread):
    """Reads the child's stdout until EOF, keeping at most ``limit`` bytes."""

    def __init__(self, stream, limit=OUTPUT_LIMIT):
        super().__init__(name='scene-reader-stdout', daemon=True)
        self._stream = stream
        self._limit = limit
        self._parts = []
        self._size = 0
        self.overflow = False

    def run(self):
        try:
            for chunk in iter(lambda: self._stream.read(CHUNK), b''):
                self._size += len(chunk)
                if self._size > self._limit:
                    self.overflow = True
                    return
                self._parts.append(chunk)
        except (OSError, ValueError):
            return

    def data(self) -> bytes:
        return b''.join(self._parts)


def _send(proc, request):
    try:
        proc.stdin.write(json.dumps(request).encode('utf-8'))
        proc.stdin.close()
    except (OSError, ValueError):
        pass  # the child is gone; its exit code tells why


def _watch(proc, drain, hooks):
    """``(exit code, None)`` once the child ends, or ``(None, kill reason)``."""
    start = hooks.clock()
    while True:
        try:
            return proc.wait(timeout=hooks.poll_seconds), None
        except subprocess.TimeoutExpired:
            pass
        if hooks.clock() - start > TIMEOUT_SECONDS:
            return None, TIMEOUT
        if hooks.rss(proc) > MEMORY_LIMIT:
            return None, OUT_OF_MEMORY
        if drain.overflow:
            return None, TOO_MUCH_OUTPUT


def _finish(proc, drain, hooks):
    code, reason = _watch(proc, drain, hooks)
    if reason is None:
        drain.join(JOIN_SECONDS)
        if drain.is_alive():  # something else still holds the pipe open
            reason = BAD_REPLY
        elif drain.overflow:
            reason = TOO_MUCH_OUTPUT
    if reason is not None:
        if code is None:  # still running (C23-1): a reaped child's PID may belong to another process now
            hooks.kill_tree(proc)
        drain.join(JOIN_SECONDS)
        return ReadResult(None, reason)
    info, error = check_reply(code, drain.data())
    return ReadResult(info, error or '')


def _close(proc):
    for stream in (proc.stdin, proc.stdout):
        try:
            if stream is not None:
                stream.close()
        except (OSError, ValueError):
            continue


def _start(hooks):
    try:
        return hooks.spawn(hooks.argv())
    except Exception as exc:  # noqa: BLE001 -- ImportError, OSError: never a 500
        logger.warning("The scene reader could not be started: %s", exc.__class__.__name__)
        return None


def _end(proc, hooks):
    """Kill the child if it still runs (C23-2: an unexpected error), then close its pipes."""
    if proc.poll() is None:
        hooks.kill_tree(proc)
    _close(proc)


def _run(request, hooks):
    job, ok = hooks.make_job()  # before the child exists (M1): only the assign sits between
    if not ok:
        return ReadResult(None, NOT_LIMITED)
    proc = None
    try:
        proc = _start(hooks)
        if proc is None:
            return ReadResult(None, NOT_STARTED)
        if not hooks.assign(job, proc):
            hooks.kill_tree(proc)
            return ReadResult(None, NOT_LIMITED)
        drain = _Drain(proc.stdout)
        drain.start()
        _send(proc, request)  # only after the child is limited: it reads nothing before this
        return _finish(proc, drain, hooks)
    finally:
        if proc is not None:
            _end(proc, hooks)
        hooks.release(job)


def build_request(path, kind, blend_path='', project_version=None):
    """The child's stdin request (SC-RD-2); ``project_version`` only when the caller checked it."""
    request = {'path': str(path), 'kind': kind, 'blend_path': blend_path}
    if project_version is not None:
        request['project_version'] = project_version
    return request


def read_scene(path, kind, blend_path='', project_version=None, hooks=Hooks(), slots=READ_SLOTS,
               slot_wait=SLOT_WAIT_SECONDS) -> ReadResult:
    """Read the scene of the file at ``path`` (``kind`` 'blend' or 'zip'); never raises."""
    if not slots.acquire(timeout=slot_wait):
        return ReadResult(None, BUSY)
    try:
        return _run(build_request(path, kind, blend_path, project_version), hooks)
    except Exception:  # noqa: BLE001 -- a failed read is never a 500 (SC-RD-2)
        logger.exception("The scene read failed unexpectedly.")
        return ReadResult(None, UNEXPECTED)
    finally:
        slots.release()
