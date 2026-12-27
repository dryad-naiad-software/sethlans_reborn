# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Running a small helper program (``nvidia-smi``, ``xdg-user-dir``) with an end to every wait (UL-PROC-3).

``subprocess.run(timeout=...)`` waits without a limit after it has killed the
program, and one that is stuck in a graphics driver does not end by a kill.
Here it is waited for ``KILL_WAIT_SECONDS`` more and then left alone: the
result says ``left_running`` and the caller decides what that means.
"""
import os
import signal
import subprocess  # nosec B404 - list-form, shell=False
import threading
import time
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, Sequence

KILL_WAIT_SECONDS = 5.0
READ_WAIT_SECONDS = 1.0  # for the last output once the program has ended; what it started may hold the pipe open
MAX_OUTPUT_BYTES = 1024 * 1024
_CHUNK = 64 * 1024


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
        self._thread = threading.Thread(target=self._read, name='helper-output', daemon=True)
        self._thread.start()

    def _read(self) -> None:
        with self._stream as stream:
            while chunk := stream.read1(_CHUNK):  # goes on past the limit, or the program would wait for us
                with self._lock:
                    room = self._limit - len(self._data)
                    self._truncated = self._truncated or len(chunk) > room
                    self._data += chunk[:room]

    def finish(self, timeout_s: float):
        self._thread.join(timeout_s)
        late = self._thread.is_alive()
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


def run(args: Sequence[str], timeout_s: float, env: Optional[Mapping[str, str]] = None, cwd: Optional[str] = None,
        max_output: int = MAX_OUTPUT_BYTES, popen: Callable = subprocess.Popen, **popen_kwargs) -> HelperResult:
    """Run ``args`` for at most ``timeout_s``; raises ``OSError`` when it cannot be started."""
    process = popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    env=None if env is None else dict(env), cwd=cwd, start_new_session=os.name == 'posix',
                    **popen_kwargs)
    deadline = time.monotonic() + timeout_s
    output = _Output(process.stdout, max_output)
    if _ended(process, deadline - time.monotonic()):
        data, truncated = output.finish(READ_WAIT_SECONDS)
        return HelperResult(process.returncode, data, truncated)
    _kill(process)
    left_running = not _ended(process, KILL_WAIT_SECONDS)
    data, truncated = output.finish(0.0 if left_running else READ_WAIT_SECONDS)
    return HelperResult(None, data, truncated, left_running)
