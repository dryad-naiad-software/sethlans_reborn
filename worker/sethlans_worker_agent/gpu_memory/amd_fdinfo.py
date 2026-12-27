# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Graphics memory per process on AMD cards under Linux, from ``/proc/<pid>/fdinfo/*`` (UL-MEM-1, UL-MEM-2).

The kernel describes every open graphics device of a process there. The
names and units are those of ``Documentation/gpu/drm-usage-stats.rst`` and
of ``amdgpu_fdinfo.c`` / ``drm_file.c`` (read in the kernel sources 5.14 to
6.18)::

    drm-driver:         amdgpu
    drm-client-id:      42              one open device; a copied descriptor repeats it
    drm-pdev:           0000:03:00.0    the card
    drm-resident-vram:  1024 MiB        memory on the card (up to 6.12 only drm-memory-vram)
    drm-resident-gtt:   512 KiB         memory outside the card (up to 6.12 only drm-memory-gtt)

A size has the unit ``KiB``, ``MiB`` or none (bytes), whichever the kernel
finds shorter. By kernel:

* 6.13 on: the names above; 5.19 to 6.12: without ``drm-resident-*``;
* 6.5 and 6.6 print the first three names twice, once from ``drm_file.c`` and
  once from ``amdgpu_fdinfo.c``: the same driver and address, but two client
  ids. The first is the open device's own, so it is the one kept;
* 5.14 to 5.18: other names (``pdev``, ``vram mem``). Such a descriptor is
  seen, its sizes are unknown;
* 5.14 is the first kernel with these figures: before it the driver writes
  nothing of its own there, so a render reads as 0, not as unknown.

Unknown is never 0:

* a process that has no amdgpu descriptor, or that is gone (also a
  descriptor that is gone when its turn comes), holds nothing;
* a process that may not be read is unknown, and with it every card;
* a descriptor without a usable card address makes every card unknown, one
  without a client id its card; one without a usable size makes that size of
  its card unknown.

A card that is unknown for one of the given processes is left out of the
map, because a sum over the map would otherwise be too low. A process that
cannot be read is one WARNING, repeated only when it was read in between.
``_refused_lock`` is a leaf lock.
"""
import logging
import os
import re
import threading
from typing import Dict, FrozenSet, Iterable, List, NamedTuple, Optional, Set, Tuple

from sethlans_worker_agent.cards.identity import card_key, key_address

logger = logging.getLogger(__name__)

PROC_ROOT = '/proc'
DRIVER = 'amdgpu'
MIB = 1024 * 1024
READ_CAP = 16 * 1024       # one descriptor's text; amdgpu writes about 2 KiB
MAX_DESCRIPTORS = 65536    # of one process; more is unknown, never read in part

_DRIVER, _ADDRESS, _CLIENT, _OLD_ADDRESS = 'drm-driver', 'drm-pdev', 'drm-client-id', 'pdev'
_VRAM = ('drm-resident-vram', 'drm-memory-vram')
_OVERFLOW = ('drm-resident-gtt', 'drm-memory-gtt')
_WANTED = frozenset((_DRIVER, _ADDRESS, _CLIENT, _OLD_ADDRESS) + _VRAM + _OVERFLOW)
_SIZE = re.compile(r'([0-9]{1,20})(?:\s*(KiB|MiB))?')
_UNITS = {None: 1, 'KiB': 1024, 'MiB': MIB}
_CLIENT_ID = re.compile(r'[0-9]{1,20}')
_GONE = (FileNotFoundError, ProcessLookupError)

PerPid = Dict[str, Dict[int, int]]   # card key -> pid -> MiB

_refused_lock = threading.Lock()     # leaf lock
_refused: Set[int] = set()           # the pids whose warning is out


class Descriptor(NamedTuple):
    """One open amdgpu device; ``None`` is unknown."""
    key: Optional[str]               # the card key
    client: Optional[str]
    vram: Optional[int]              # bytes on the card
    overflow: Optional[int]          # bytes outside the card


class CardUse(NamedTuple):
    """MiB per card key and pid; a card key that is missing is unknown, an empty map means no use."""
    vram: PerPid
    overflow: PerPid


def _fields(text: str) -> Dict[str, Optional[str]]:
    """The wanted ``name: value`` lines.

    A name given twice with two values has the value ``None`` (neither is trusted), except the client id: the
    first one is the open device's (module doc, kernels 6.5 and 6.6).
    """
    found: Dict[str, Optional[str]] = {}
    for line in text.split('\n'):
        name, separator, value = line.partition(':')
        name = name.strip()
        if not separator or name not in _WANTED:
            continue
        value = value.strip()
        if found.setdefault(name, value) != value and name != _CLIENT:
            found[name] = None
    return found


def _size(fields: Dict[str, Optional[str]], names: Tuple[str, ...]) -> Optional[int]:
    """Bytes under the first of ``names`` that is there; ``None`` without one, or when it is not a size."""
    value = next((fields[name] for name in names if name in fields), None)
    match = _SIZE.fullmatch(value or '')
    return int(match.group(1)) * _UNITS[match.group(2)] if match else None


def parse_descriptor(text: str) -> Optional[Descriptor]:
    """The amdgpu device one fdinfo text describes; ``None`` for every other file and driver."""
    fields = _fields(text)
    if _DRIVER not in fields:
        return Descriptor(card_key(fields[_OLD_ADDRESS]), None, None, None) if _OLD_ADDRESS in fields else None
    if fields[_DRIVER] is not None and fields[_DRIVER] != DRIVER:
        return None
    client = fields.get(_CLIENT)
    return Descriptor(card_key(fields.get(_ADDRESS)), client if _CLIENT_ID.fullmatch(client or '') else None,
                      _size(fields, _VRAM), _size(fields, _OVERFLOW))


def _read(path: str) -> str:
    with open(path, 'rb') as handle:
        return handle.read(READ_CAP).decode('utf-8', errors='replace')


def _process_name(pid: int, proc_root: str) -> str:
    try:
        name = _read(os.path.join(proc_root, str(int(pid)), 'comm')).strip()
    except OSError:
        name = ''
    return ascii(name) if name else 'name unknown'


def _note_refused(pid: int, proc_root: str, why: Optional[object]) -> None:
    """``why`` the process could not be read, ``None`` when it could."""
    with _refused_lock:
        first = why is not None and pid not in _refused
        if why is None:
            _refused.discard(pid)
        else:
            _refused.add(pid)
    if first:
        logger.warning("The graphics memory of process %d (%s) cannot be read, so it is unknown on every AMD card: %s",
                       pid, _process_name(pid, proc_root), why)


def _forget_ended(pids: Iterable[int]) -> None:
    """A pid that is no longer asked for has ended; a later process may get its number."""
    with _refused_lock:
        _refused.intersection_update(pids)


def read_process(pid: int, proc_root: str = PROC_ROOT) -> Optional[Tuple[Descriptor, ...]]:
    """The process's amdgpu descriptors: ``()`` when it has none or is gone, ``None`` when it cannot be read."""
    folder = os.path.join(proc_root, str(int(pid)), 'fdinfo')
    found: List[Descriptor] = []
    try:
        names = os.listdir(folder)
        if len(names) > MAX_DESCRIPTORS:
            _note_refused(pid, proc_root, f"it has {len(names)} open files")
            return None
        for name in names:
            try:
                descriptor = parse_descriptor(_read(os.path.join(folder, name)))
            except _GONE:
                continue  # closed since the listing, or the process ended: it holds nothing any more
            if descriptor is not None:
                found.append(descriptor)
    except _GONE:
        found = []
    except OSError as exc:
        _note_refused(pid, proc_root, exc)
        return None
    _note_refused(pid, proc_root, None)
    return tuple(found)


class _Totals:
    """Bytes per card and pid while the processes are read, and the cards found unknown."""

    def __init__(self, keys: Iterable[str]):
        self._keys = {key_address(key): key for key in keys}
        self._vram: Dict[str, Dict[int, int]] = {key: {} for key in self._keys.values()}
        self._overflow: Dict[str, Dict[int, int]] = {key: {} for key in self._keys.values()}
        self._seen = set()

    def add(self, pid: int, descriptor: Descriptor) -> None:
        if descriptor.key is None:
            self._vram.clear()
            self._overflow.clear()
            return
        key = self._keys.get(key_address(descriptor.key))
        if key is None or (key, descriptor.client) in self._seen:
            return  # a card nobody asked for, or a copy of a counted descriptor
        known = descriptor.client is not None  # without the id a copy cannot be told: no figure for the card
        self._seen.update({(key, descriptor.client)} if known else ())
        self._count(self._vram, key, pid, descriptor.vram if known else None)
        self._count(self._overflow, key, pid, descriptor.overflow if known else None)

    @staticmethod
    def _count(totals: Dict[str, Dict[int, int]], key: str, pid: int, size: Optional[int]) -> None:
        if size is None:
            totals.pop(key, None)
        elif key in totals:
            totals[key][pid] = totals[key].get(pid, 0) + size

    def result(self) -> CardUse:
        return CardUse(*({key: {pid: size // MIB for pid, size in by_pid.items()} for key, by_pid in totals.items()}
                         for totals in (self._vram, self._overflow)))


def attribute(keys: Iterable[str], pids: FrozenSet[int], proc_root: str = PROC_ROOT) -> CardUse:
    """The memory the given processes hold on the given AMD cards (card keys) and outside them.

    Only these processes are read. A descriptor shared by two of them counts for the lower pid. Without a
    process folder (``proc_root``) every card is unknown.
    """
    if not os.path.isdir(os.path.join(proc_root, 'self')):
        return CardUse({}, {})
    _forget_ended(pids)
    totals, refused = _Totals(keys), False
    for pid in sorted(pids):
        found = read_process(pid, proc_root)
        refused = refused or found is None
        for descriptor in found or ():
            totals.add(pid, descriptor)
    return CardUse({}, {}) if refused else totals.result()


def reset_for_tests() -> None:
    """Forget which processes were warned about. Test-only hook."""
    with _refused_lock:
        _refused.clear()
