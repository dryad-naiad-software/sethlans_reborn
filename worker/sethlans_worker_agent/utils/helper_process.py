# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Running a small helper program (``nvidia-smi``, ``xdg-user-dir``) with an end to every wait (UL-PROC-3).

``subprocess.run(timeout=...)`` waits without a limit after it has killed the
program, and one that is stuck in a graphics driver does not end by a kill.
Here it is waited for ``KILL_WAIT_SECONDS`` more and then left alone: the
result says ``left_running`` and the caller decides what that means. Such a
program is not started again while this process lives (``LeftRunning``), so
neither programs nor reading threads pile up behind it.

A program that ends but leaves a child with its output pipe leaves the thread
that reads the pipe, until that child ends. While ``MAX_LATE_READERS`` of them
are alive the program is not started either; it is again once one has ended.

Standard library only: the folder probe loads this module too.
"""
import errno
import logging
import os
import signal
import subprocess  # nosec B404 - list-form, shell=False
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set

KILL_WAIT_SECONDS = 5.0
STOP_POLL_SECONDS = 0.1  # how often a caller's ``stop_asked`` is asked
READ_WAIT_SECONDS = 1.0  # for the last output once the program has ended; what it started may hold the pipe open
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_LATE_READERS = 8  # of one program
_CHUNK = 64 * 1024

logger = logging.getLogger(__name__)

_left_lock = threading.Lock()  # leaf lock over both
_left: Set[str] = set()        # the programs that could not be ended
_late: Dict[str, List[threading.Thread]] = {}  # program -> the threads that were still reading when it was given up


class LeftRunning(OSError):
    """An earlier run of the program could not be ended."""


@dataclass(frozen=True)
class HelperResult:
    returncode: Optional[int]   # None: it had to be stopped
    output: bytes = b''         # its standard output, at most ``max_output`` bytes
    truncated: bool = False     # not all of its output is here: too long, or it did not come in time
    left_running: bool = False  # it did not end after the kill

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.truncated


class _Output:
    """Reads one pipe to its end in a daemon thread, which alone closes it: a close waits for a running read."""

    def __init__(self, stream, limit: int):
        self._stream, self._limit = stream, limit
        self._data, self._truncated = bytearray(), False
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._read, name='helper-output', daemon=True)
        self.thread.start()

    def _read(self) -> None:
        with self._stream as stream:
            while chunk := stream.read1(_CHUNK):  # goes on past the limit, or the program would wait for us
                with self._lock:
                    room = self._limit - len(self._data)
                    self._truncated = self._truncated or len(chunk) > room
                    self._data += chunk[:room]

    def finish(self, timeout_s: float):
        self.thread.join(timeout_s)
        late = self.thread.is_alive()
        with self._lock:
            return bytes(self._data), self._truncated or late


def _kill(process) -> None:
    """The program, and except on Windows what it started. Not reaped yet: its PID and group are still its own."""
    if hasattr(os, 'killpg'):
        try:
            os.killpg(process.pid, signal.SIGKILL)
            return
        except OSError:  # macOS refuses a group whose leader has just ended
            pass
    process.kill()


def _ended(process, timeout_s: float) -> bool:
    try:
        process.wait(timeout=max(0.0, timeout_s))
        return True
    except subprocess.TimeoutExpired:
        return False


def _ended_unless_stopped(process, timeout_s: float, stop_asked: Optional[Callable[[], bool]]) -> bool:
    """``_ended``, but false as soon as ``stop_asked()`` is true."""
    if stop_asked is None:
        return _ended(process, timeout_s)
    deadline = time.monotonic() + timeout_s
    while not _ended(process, min(STOP_POLL_SECONDS, deadline - time.monotonic())):
        if stop_asked() or time.monotonic() >= deadline:
            return False
    return True


def _note_left(program: str) -> None:
    with _left_lock:
        _left.add(program)
    logger.error("%s could not be ended. It is not started again until the worker has been restarted.", program)


def is_left_running(program: str) -> bool:
    """A run of ``program`` could not be ended; ``run`` refuses it."""
    with _left_lock:
        return program in _left


def _note_late(program: str, reader: threading.Thread) -> None:
    if reader.is_alive():
        with _left_lock:
            _late.setdefault(program, []).append(reader)


def _check_may_start(program: str) -> None:
    if is_left_running(program):
        raise LeftRunning(errno.EBUSY, 'an earlier run of it could not be ended', program)
    with _left_lock:
        late = _late[program] = [reader for reader in _late.get(program, ()) if reader.is_alive()]
    if len(late) >= MAX_LATE_READERS:
        raise OSError(errno.EAGAIN, 'programs started by earlier runs of it still hold their output', program)


def reset_for_tests() -> None:
    with _left_lock:
        _left.clear()
        _late.clear()


def run(args: Sequence[str], timeout_s: float, env: Optional[Mapping[str, str]] = None, cwd: Optional[str] = None,
        max_output: int = MAX_OUTPUT_BYTES, popen: Callable = subprocess.Popen,
        kill_wait_s: float = KILL_WAIT_SECONDS, stop_asked: Optional[Callable[[], bool]] = None,
        **popen_kwargs) -> HelperResult:
    """Run ``args`` for at most ``timeout_s``, and no longer once ``stop_asked()`` is true.

    Raises ``OSError`` when it cannot be started, ``LeftRunning`` (one too) when it may not be started again.
    """
    _check_may_start(args[0])
    process = popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    env=None if env is None else dict(env), cwd=cwd, start_new_session=os.name == 'posix',
                    **popen_kwargs)
    deadline = time.monotonic() + timeout_s
    output = _Output(process.stdout, max_output)
    if _ended_unless_stopped(process, deadline - time.monotonic(), stop_asked):
        data, truncated = output.finish(READ_WAIT_SECONDS)
        _note_late(args[0], output.thread)
        return HelperResult(process.returncode, data, truncated)
    _kill(process)
    left_running = not _ended(process, kill_wait_s)
    if left_running:
        _note_left(args[0])
    data, truncated = output.finish(0.0 if left_running else READ_WAIT_SECONDS)
    _note_late(args[0], output.thread)
    return HelperResult(None, data, truncated, left_running)
