# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The free devices a poll names (TL-2, TL-7), in the order a reservation would use them.

``WorkerCapacity.free_device_keys()`` delegates here. The list follows ``reserve_for_job``: split mode
lists the free cards in PCI address order, combined mode lists all card keys joined by ``+`` (only while
that slot is free), then ``cpu`` when the CPU slot is free. Only devices cleared by the benchmark
gate (BM-10) are listed, and nothing GPU-side while a slot rebuild is pending. Taken from one
``_lock`` snapshot, so the answer matches what a reservation would see at that moment.
"""
from typing import TYPE_CHECKING, List

from sethlans_worker_agent.capacity import bench_gate

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sethlans_worker_agent.capacity.slots import WorkerCapacity

MAX_FREE_DEVICES = 17  # TL-2: the manager refuses a longer list


def free_device_keys(capacity: 'WorkerCapacity') -> List[str]:
    """Free, cleared device keys in reservation order; empty when nothing is free."""
    with capacity._lock:
        keys: List[str] = []
        if capacity._gpu_free_locked():  # no rebuild pending, and the gate counted (BM-10)
            card_keys = capacity._profile.card_keys
            if capacity._profile.gpu_mode == "combined":
                keys.append('+'.join(card_keys))
            else:
                cleared = bench_gate.cleared_locked(capacity)
                keys.extend(key for key in card_keys if key in cleared and key not in capacity._gpu_assignments)
        if capacity._cpu_free_locked():
            keys.append('cpu')
    return keys[:MAX_FREE_DEVICES]
