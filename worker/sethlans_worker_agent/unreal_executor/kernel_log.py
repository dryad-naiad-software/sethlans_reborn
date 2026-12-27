# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One bounded look at the system's kernel log (#756 UL-HANG-2).

``read(command, env)`` runs ``JOURNALCTL`` once and returns its entries,
oldest first, or ``None`` when the log cannot be read: no such program, no
right to the log (an ordinary user often has none), an error, more than
``TIMEOUT_SECONDS``, more than ``MAX_BYTES``, no entry at all, or a stop of the
job (``stop_asked``, asked every ``_POLL_SECONDS``). Output over the limit is
not used in part: the newest entries come last, so they are what a cut would
lose. An unreadable log is an ordinary answer, said once in the worker log,
and changes nothing for the render.

The program is looked up in ``PATH`` of ``env`` (the environment of the
Unreal start, so without the libraries of a packaged worker). Its output goes
to a temporary file: no pipe can fill up and no thread is needed. A program
that does not end after a kill is left after ``KILL_WAIT_SECONDS``.

**Log text is untrusted.** ``parse`` takes whole JSON objects only and keeps
three fields of an entry that came from the kernel itself (``_TRANSPORT``,
which no program can set), each checked for type and form: the boot id, the
time the journal received it (microseconds of ``CLOCK_MONOTONIC``, the clock
of ``time.monotonic()`` on Linux) and the text. journalctl writes ``null``
for a field over 4096 bytes and a list of numbers for one that is not
printable text; such an entry is skipped, as is any other that does not fit.
"""
import json
import logging
import os
import re
import shutil
import subprocess  # nosec B404 - list-form, shell=False
import tempfile
import time
from typing import Callable, List, Mapping, NamedTuple, Optional, Sequence

logger = logging.getLogger(__name__)

MB = 1024 * 1024
MAX_ENTRIES = 2000
JOURNALCTL = ('journalctl', '-k', '-n', str(MAX_ENTRIES), '-o', 'json', '--no-pager')
TIMEOUT_SECONDS = 10.0
MAX_BYTES = 4 * MB
KILL_WAIT_SECONDS = 5.0
_POLL_SECONDS = 0.1

_BOOT_ID = re.compile(r'[0-9a-f]{32}')
_MICROSECONDS = re.compile(r'[0-9]{1,20}', re.ASCII)


class Entry(NamedTuple):
    boot_id: str        # 32 hex digits, no dashes
    monotonic_us: int
    message: str


class _Unreadable(Exception):
    """The log gives no usable answer; the text says why (for the worker log)."""


def _entry(line: bytes) -> Optional[Entry]:
    try:
        fields = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(fields, dict) or fields.get('_TRANSPORT') != 'kernel':
        return None
    boot, stamp, message = (fields.get(name) for name in ('_BOOT_ID', '__MONOTONIC_TIMESTAMP', 'MESSAGE'))
    if not all(isinstance(value, str) for value in (boot, stamp, message)):
        return None
    if not _BOOT_ID.fullmatch(boot) or not _MICROSECONDS.fullmatch(stamp):
        return None
    return Entry(boot, int(stamp), message)


def parse(output: bytes) -> List[Entry]:
    """The usable entries of ``journalctl -o json`` output, in its order."""
    return [entry for entry in map(_entry, output.split(b'\n')) if entry is not None]


def _wait(process, output, deadline: float, clock: Callable[[], float], stop_asked: Callable[[], bool]) -> None:
    """Until the program ends; raises when it takes too long or writes too much."""
    while True:
        try:
            code = process.wait(timeout=_POLL_SECONDS)
        except subprocess.TimeoutExpired:
            code = None
        if os.fstat(output.fileno()).st_size > MAX_BYTES:
            raise _Unreadable(f"it gave more than {MAX_BYTES // MB} MB")
        if code is not None:
            if code != 0:
                raise _Unreadable(f"it ended with exit code {code}")
            return
        if clock() >= deadline:
            raise _Unreadable(f"it took longer than {int(TIMEOUT_SECONDS)} s")
        if stop_asked():
            raise _Unreadable("the job is being stopped")


def _end(process) -> None:
    if process.poll() is not None:
        return
    process.kill()
    try:
        process.wait(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        logger.warning("The program that reads the system log did not end; it is left alone.")


def _run(command: Sequence[str], env: Mapping[str, str], popen: Callable, clock: Callable[[], float],
         stop_asked: Callable[[], bool]) -> bytes:
    program = shutil.which(command[0], path=env.get('PATH', ''))
    if program is None:
        raise _Unreadable("the program was not found")
    with tempfile.TemporaryFile() as output:
        process = popen([program, *command[1:]], stdin=subprocess.DEVNULL, stdout=output,
                        stderr=subprocess.DEVNULL, env=dict(env), shell=False)  # nosec B603 - fixed list
        try:
            _wait(process, output, clock() + TIMEOUT_SECONDS, clock, stop_asked)
        finally:
            _end(process)
        output.seek(0)
        return output.read(MAX_BYTES)


def read(command: Sequence[str], env: Mapping[str, str], stop_asked: Callable[[], bool] = lambda: False,
         popen: Callable = subprocess.Popen, clock: Callable[[], float] = time.monotonic) -> Optional[List[Entry]]:
    """The kernel log's newest entries, oldest first; ``None`` when it cannot be read."""
    try:
        entries = parse(_run(command, env, popen, clock, stop_asked))
        if not entries:
            raise _Unreadable("it gave no entry; this account may not be allowed to read it")
    except (_Unreadable, OSError) as exc:
        logger.info("The system log (%s) could not be read: %s. The time limits of the render stay as they are.",
                    command[0], exc)
        return None
    return entries
