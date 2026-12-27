# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
RAM figures on Linux (UL-MEM-3), in bytes, from ``/proc``.

* ``ws_and_commit(pid)``: the proportional share of what the process has in
  RAM (``Pss`` of ``smaps_rollup``), or its private pages (``RssAnon`` of
  ``status``) where the share may not be read; and what counts against the
  system's limit. With strict accounting that is every private writable page,
  used or not (``VmData`` + ``VmStk``). Without it the system promises more
  than it has and only what is in use counts: the first figure plus swap.
* ``commit_headroom()``: ``CommitLimit - Committed_AS`` with strict
  accounting (``vm.overcommit_memory`` 2), else ``NOT_LIMITED``: a figure,
  so it can be compared, above any need. Unreadable raises.

``smaps_rollup`` can wait for a process that is stuck in a driver:
``ws_and_commit`` is for a thread that nobody waits for (``session_ram``).
"""
from pathlib import Path
from typing import Dict, Tuple

from sethlans_worker_agent.unreal_executor.process_memory import ProcessMemoryError, ProcessMemoryGone

PROC = Path('/proc')
NOT_LIMITED = 1 << 62
STRICT = '2'  # vm.overcommit_memory
_MAX_BYTES = 64 * 1024
_NO_SHARE = (PermissionError, FileNotFoundError, ProcessLookupError)  # not allowed, an old kernel, or it is ending


def _read(name: str) -> str:
    with open(PROC / name, 'rb') as handle:
        return handle.read(_MAX_BYTES).decode('utf-8', 'replace')


def _sizes(text: str) -> Dict[str, int]:
    """Every ``Name:  123 kB`` line, in bytes."""
    found = {}
    for line in text.splitlines():
        name, _colon, value = line.partition(':')
        fields = value.split()
        if len(fields) == 2 and fields[1] == 'kB' and fields[0].isdigit():
            found[name] = int(fields[0]) * 1024
    return found


def _strict() -> bool:
    mode = _read('sys/vm/overcommit_memory').strip()
    if mode not in ('0', '1', STRICT):
        raise ProcessMemoryError(f"vm.overcommit_memory is {mode[:20]!r}")
    return mode == STRICT


def _status(pid: int) -> Dict[str, int]:
    try:
        sizes = _sizes(_read(f'{pid}/status'))
    except (FileNotFoundError, ProcessLookupError) as exc:
        raise ProcessMemoryGone(f"process {pid} has ended") from exc
    if 'VmRSS' not in sizes:  # a zombie: its memory is already given back
        raise ProcessMemoryGone(f"process {pid} has ended")
    return sizes


def ws_and_commit(pid: int) -> Tuple[int, int]:
    """``(RAM, commit)`` of ``pid``; ``ProcessMemoryGone`` when it has ended, else ``ProcessMemoryError``."""
    try:
        status = _status(pid)
        try:
            share = _sizes(_read(f'{pid}/smaps_rollup')).get('Pss')
        except _NO_SHARE:
            share = None
        ws = status['RssAnon'] if share is None else share
        return ws, status['VmData'] + status['VmStk'] if _strict() else ws + status['VmSwap']
    except KeyError as exc:
        raise ProcessMemoryError(f"/proc/{pid}/status has no {exc.args[0]}") from exc
    except ProcessMemoryError:
        raise
    except OSError as exc:
        raise ProcessMemoryError(f"/proc/{pid} could not be read ({type(exc).__name__})") from exc


def commit_headroom() -> int:
    """Bytes the system may still promise; negative when over the limit, ``NOT_LIMITED`` without one."""
    try:
        if not _strict():
            return NOT_LIMITED
        info = _sizes(_read('meminfo'))
        return info['CommitLimit'] - info['Committed_AS']
    except KeyError as exc:
        raise ProcessMemoryError(f"/proc/meminfo has no {exc.args[0]}") from exc
    except ProcessMemoryError:
        raise
    except OSError as exc:
        raise ProcessMemoryError(f"/proc could not be read ({type(exc).__name__})") from exc
