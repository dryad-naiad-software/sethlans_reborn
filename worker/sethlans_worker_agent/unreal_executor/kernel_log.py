# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One bounded look at the system's kernel log (#756 UL-HANG-2).

``read(command, env)`` runs ``command`` (``system_table``: journalctl) once and returns its entries,
oldest first, or ``None`` when the log cannot be read: no such program, no
right to the log (an ordinary user often has none), an error, more than
``timeout_s``, more than ``MAX_BYTES``, no entry at all, or a stop of the
job (``stop_asked``). Output over the limit is not used in part: the newest
entries come last, so they are what a cut would lose. An unreadable log is an
ordinary answer, said in the worker log, and changes nothing for the render.

The program is looked up in ``PATH`` of ``env`` (the environment of the
Unreal start, so without the libraries of a packaged worker).
``utils.helper_process`` runs it: one that does not end after a kill is left
alone and not started again before the worker restarts (UL-PROC-3).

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
import re
import shutil
import subprocess  # nosec B404 - only named as the default of a parameter
from typing import Callable, List, Mapping, NamedTuple, Optional, Sequence

from sethlans_worker_agent.utils import helper_process

logger = logging.getLogger(__name__)

MB = 1024 * 1024
TIMEOUT_SECONDS = 10.0
MAX_BYTES = 4 * MB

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


def _run(command: Sequence[str], env: Mapping[str, str], stop_asked: Callable[[], bool], popen: Callable,
         timeout_s: float) -> bytes:
    program = shutil.which(command[0], path=env.get('PATH', ''))
    if program is None:
        raise _Unreadable("the program was not found")
    result = helper_process.run([program, *command[1:]], timeout_s, env=env, max_output=MAX_BYTES,
                                popen=popen, stop_asked=stop_asked)
    if result.returncode is None:
        raise _Unreadable(f"it took longer than {int(timeout_s)} s, or the job is being stopped")
    if result.returncode != 0:
        raise _Unreadable(f"it ended with exit code {result.returncode}")
    if result.truncated:
        raise _Unreadable(f"it gave more than {MAX_BYTES // MB} MB, or not all of it in time")
    return result.output


def read(command: Sequence[str], env: Mapping[str, str], stop_asked: Callable[[], bool] = lambda: False,
         popen: Callable = subprocess.Popen, timeout_s: float = TIMEOUT_SECONDS) -> Optional[List[Entry]]:
    """The kernel log's newest entries, oldest first; ``None`` when it cannot be read."""
    try:
        entries = parse(_run(command, env, stop_asked, popen, timeout_s))
        if not entries:
            raise _Unreadable("it gave no entry; this account may not be allowed to read it")
    except (_Unreadable, OSError) as exc:
        logger.info("The system log (%s) could not be read: %s. It cannot tell whether the graphics card failed.",
                    command[0], exc)
        return None
    return entries
