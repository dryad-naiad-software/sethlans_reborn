# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Does the kernel log hold a lasting fault of this render or its card (#756 UL-HANG-2)?

``find`` reads entries oldest first and answers with a short name of the
fault that still stands at the end, or ``''``. An entry counts when it is of
this boot, later than the start of the render and not older than
``FAULT_LEAD_SECONDS`` before the render went silent (a fault the render has
long got over is not why it is silent now), and when its text starts with
one of the driver's own forms and names the render's card. Everything after
the matched start is ignored, because it can hold a program's name. The
answer is made of our own words and a number, never of text from the log.

NVIDIA (``krcReportXid`` of the open kernel modules; the address has no
function, a virtual part of a card adds ``GPU-I:..``)::

    NVRM: Xid (PCI:0000:01:00): 109, pid=5408, name=<program>, Ch 00000096, errorString CTX SWITCH TIMEOUT, Info ..
    NVRM: Xid (PCI:0000:01:00): 109, pid='<unknown>', name=<unknown>, Ch 0000008e, ..

With a PID, the fault is ours when a process of the render has it. Without
one (newer drivers then leave ``pid=`` out altogether) the card decides. Only
the numbers in ``LASTING_XIDS`` count: those seen to leave a render without
an end.

AMD (``amdgpu_job_timedout``, ``amdgpu_device_gpu_recover``; the driver's name
may appear once or twice, here it is left out)::

    ring gfx_0.0.0 timeout, signaled seq=11394, emitted seq=11396     noted only, see below
    ring gfx_0.0.0 timeout, but soft recovered                        noted only
    Ring gfx_0.0.0 reset failed  (older: ``reset failure``)           a fault
    GPU recovery disabled.                                            a fault
    GPU reset begin!                                                  a fault
    GPU reset(1) failed  (7.0: ``failed with error -110``)            a fault
    GPU reset end with ret = -19  (written after an error only)       a fault
    Ring gfx_0.0.0 reset succeeded  (from 6.15)                       the fault is over
    GPU reset(1) succeeded!                                           the fault is over
    [drm] device wedged, but recovered through reset  (from 6.15)     the fault is over

A ring's timeout alone says nothing about how it went on: kernels 6.12 to
6.14 can reset the one ring and print no success (6.12 nothing at all, the
next two only ``Starting gfx_0.0.0 ring reset``). A timeout that was not
cured is followed by one of the faults above. ``GPU reset succeeded, trying
to resume`` is a step on the way, not the end. Kernels up to 6.10 write the
ring's lines without an address; they are not used.

``find_after_end`` is for a start that failed by itself (#783). An Xid of
``LASTING_XIDS`` that names one of its processes is enough. Every other line
(another Xid of it, an Xid without a PID, everything of AMD, which never names a
process) may be about another program or harmless, and counts only when Unreal's
own log says that the device was lost. A cured reset counts then as well: the
card came back, but the start had already lost it. ``FOLLOWING_XIDS`` never count:
45, for one, is written when the driver cleans up after a program that was ended.
"""
import logging
import os
import re
from typing import Callable, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from sethlans_worker_agent.gpu_memory.pci import pci_slot
from sethlans_worker_agent.unreal_executor import kernel_log
from shared import process_mark

logger = logging.getLogger(__name__)

LASTING_XIDS = frozenset({109})   # grows by evidence only
FOLLOWING_XIDS = frozenset({45, 63, 64, 92, 154})  # clean-up, memory housekeeping, a summary: never the cause
FAULT_LEAD_SECONDS = 300.0        # how long before the silence its fault may have been reported

_XID = re.compile(r'NVRM: Xid \(PCI:([0-9a-fA-F:.]{1,24})(?: GPU-I:[^)]{1,40})?\): ([0-9]{1,6}),'
                  r'(?: pid=([0-9]+)\b)?', re.ASCII)
_NOTED, _OVER = 'noted', 'over'   # what an AMD line says that is not a fault
_AMDGPU = re.compile(r'amdgpu ([0-9a-fA-F:.]{1,24}): (?:amdgpu: )?', re.ASCII)
_AMD_LINES = tuple((re.compile(text, re.ASCII), meaning) for text, meaning in (
    (r'ring \S{1,32} timeout', _NOTED),
    (r'Ring \S{1,32} reset fail(?:ed|ure)', 'ring reset failed'),
    (r'GPU recovery disabled', 'GPU recovery disabled'),
    (r'GPU reset begin', 'GPU reset'),
    (r'GPU reset\([0-9]{1,10}\) failed', 'GPU reset failed'),
    (r'GPU reset end with ret', 'GPU reset failed'),
    (r'Ring \S{1,32} reset succeeded', _OVER),
    (r'GPU reset\([0-9]{1,10}\) succeeded', _OVER),
    (r'\[drm\] device wedged[^,]{0,40}, (?:but recovered through reset|no recovery needed)', _OVER),
))

_AFTER_END = {_NOTED: 'ring timeout', _OVER: 'GPU reset'}  # their names in ``find_after_end``

Slot = Tuple[int, int, int]


def _xid(text: str, slot: Slot, pids: FrozenSet[int]) -> Tuple[int, bool]:
    """The number of an Xid of this card and whether it names one of ``pids``; 0 when the line is no such Xid or
    names another program."""
    match = _XID.match(text)
    if match is None or pci_slot(match.group(1)) != slot:
        return 0, False
    pid = match.group(3)
    named = pid is not None and pid in {str(own) for own in pids}
    return (int(match.group(2)), named) if named or pid is None else (0, False)


def _nvidia(text: str, slot: Slot, pids: FrozenSet[int]) -> str:
    number, _named = _xid(text, slot, pids)
    return f"Xid {number}" if number in LASTING_XIDS else ''


def _amd(text: str, slot: Slot) -> str:
    """What this line says about the card, or ``''``."""
    start = _AMDGPU.match(text)
    if start is None or pci_slot(start.group(1)) != slot:
        return ''
    return next((meaning for pattern, meaning in _AMD_LINES if pattern.match(text, start.end())), '')


def _around(entries: Iterable[kernel_log.Entry], boot_id: str, started: float, since: float) -> List[str]:
    """The texts of this boot since the start of the render, from ``FAULT_LEAD_SECONDS`` before ``since`` on."""
    earliest_us = max(started, since - FAULT_LEAD_SECONDS) * 1_000_000
    return [entry.message for entry in entries if entry.boot_id == boot_id and entry.monotonic_us > earliest_us]


def find(entries: Iterable[kernel_log.Entry], slot: Slot, pids: FrozenSet[int], boot_id: str,
         started: float, since: float) -> str:
    """The lasting fault of the render, or ``''``.

    ``slot``: the render's card; ``pids``: its live processes; ``started``: its start and ``since``: the start of
    its silence, both by ``time.monotonic()``.
    """
    nvidia = amd = ''
    noted = 0
    for text in _around(entries, boot_id, started, since):
        nvidia = _nvidia(text, slot, pids) or nvidia
        said = _amd(text, slot)
        if said in (_NOTED, _OVER):
            noted += 1
        if said != _NOTED:
            amd = '' if said == _OVER else said or amd
    if noted:
        logger.info("The graphics card's driver reported %d timeout(s) or recoveries around this silence.", noted)
    return nvidia or amd


def find_after_end(entries: Iterable[kernel_log.Entry], slot: Slot, pids: FrozenSet[int], boot_id: str,
                   started: float, ended: float, device_lost: bool) -> str:
    """The fault behind a start that failed at ``ended``, or ``''``. ``pids``: every process it had;
    ``device_lost``: Unreal says that it lost the card."""
    other = amd = ''
    for text in _around(entries, boot_id, started, ended):
        number, named = _xid(text, slot, pids)
        if number in LASTING_XIDS and (named or device_lost):
            return f"Xid {number}"
        other = other or (f"Xid {number}" if number and number not in FOLLOWING_XIDS else '')
        said = _amd(text, slot)
        amd = said if said not in ('', _NOTED, _OVER) else amd or _AFTER_END.get(said, '')
    return (other or amd) if device_lost else ''


def current_boot_id() -> str:
    """This boot's id as the journal writes it (no dashes); ``''`` when it cannot be told."""
    try:
        return process_mark.start_mark(os.getpid()).boot_id.replace('-', '').lower()
    except Exception as exc:  # noqa: BLE001 - start_mark: any exception is a doubt
        logger.info("The id of this start of the computer could not be read: %s", exc)
        return ''


class FaultReader:
    """Looks into the kernel log for one render on the card ``slot``."""

    def __init__(self, command: Sequence[str], env: Mapping[str, str], slot: Slot, started: float,
                 stop_asked: Callable[[], bool],
                 read: Callable[..., Optional[List[kernel_log.Entry]]] = kernel_log.read,
                 boot_id: Callable[[], str] = current_boot_id):
        self._command, self._env, self._slot, self._started = tuple(command), env, slot, started
        self._stop_asked, self._read, self._boot_id = stop_asked, read, boot_id

    def _entries(self) -> Tuple[Optional[List[kernel_log.Entry]], str]:
        """The log and this boot's id; ``None`` when it cannot be read."""
        boot_id = self._boot_id()
        return (self._read(self._command, self._env, self._stop_asked) if boot_id else None), boot_id

    def fault(self, pids: Iterable[int], since: float) -> str:
        """One look: the lasting fault behind a silence that began at ``since``, or ``''`` (also when nothing
        can be read)."""
        entries, boot_id = self._entries()
        return find(entries, self._slot, frozenset(pids), boot_id, self._started, since) if entries else ''

    def fault_after_end(self, pids: Iterable[int], ended: float, device_lost: bool) -> Optional[str]:
        """One look after a failed end (``find_after_end``); ``None`` when the log cannot be read."""
        entries, boot_id = self._entries()
        if entries is None:
            return None
        return find_after_end(entries, self._slot, frozenset(pids), boot_id, self._started, ended, device_lost)
