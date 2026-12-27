# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What given processes hold on each graphics card, taken from one reading (UL-MEM-1, UL-MEM-2).

``of_pids(reading, pids)`` answers for every card the reading's backend
reads, also for those cut from ``reading.gpus``. ``None`` is unknown and
never 0: a card that is unknown for one of the sample's processes, and the
overflow on NVIDIA cards, which no source gives.

A process that ended before the sample holds 0. The caller knows when its
own process ended and must not take that for "uses no card".
"""
from typing import Dict, FrozenSet, Mapping, NamedTuple, Optional

from sethlans_worker_agent.gpu_memory.types import GpuMemoryReading


class ProcessUse(NamedTuple):
    vram_mb: Dict[str, Optional[int]]      # card key (``pci:dddd:bb:dd.f``) -> MiB on the card
    overflow_mb: Dict[str, Optional[int]]  # card key -> MiB outside the card
    not_asked: FrozenSet[int]              # pids the sample was not given: they are not in the sums


def _sums(keys, per_pid: Optional[Mapping[str, Mapping[int, int]]], pids: FrozenSet[int]) -> Dict[str, Optional[int]]:
    per_pid = per_pid or {}
    return {key: sum(used for pid, used in per_pid[key].items() if pid in pids) if key in per_pid else None
            for key in keys}


def of_pids(reading: Optional[GpuMemoryReading], pids: FrozenSet[int]) -> Optional[ProcessUse]:
    """The memory of ``pids`` per card; ``None`` without a reading that asked per process (``reading.asked``)."""
    if reading is None or reading.asked is None:
        return None
    keys = reading.asked.keys
    return ProcessUse(_sums(keys, reading.per_pid, pids), _sums(keys, reading.per_pid_shared, pids),
                      frozenset(pids) - reading.asked.pids)
