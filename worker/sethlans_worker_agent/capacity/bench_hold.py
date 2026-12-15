# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The benchmark's hold on a device (BM-4, BM-6).

A benchmark holds its device like a job does, under the owner ``BENCH_OWNER``: job ids are positive and a
retained owner is ``-job_id - 1`` (at most -2, ``unreal_hold.retained_owner``), so -1 is free. The device is
a card key, or ``cpu`` for the CPU slot.

``hold`` is **one** check-and-set under ``WorkerCapacity._lock``. Its free test is not the gated one
(``bench_gate``): a device that has not passed yet is exactly the one that must be free to run, so the
test asks only whether anything holds it. It never overwrites another owner. Release is
``capacity.release_slot(BENCH_OWNER)``.

The negative owner makes the benchmark behave like a retained hold elsewhere: a slot rebuild does not wait
for it and a lost card does not stop it (the run fails on its own); a rebuild changes the settings
signature, so the row it posts is no longer current and the device is due again.

Lock order: ``WorkerCapacity._lock`` -> ``rebuild._lock``, as everywhere in the capacity package.
"""
from typing import TYPE_CHECKING, Optional, Tuple

from sethlans_worker_agent.benchmark import due
from sethlans_worker_agent.capacity import rebuild, unreal_hold
from sethlans_worker_agent.cards.identity import key_address

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sethlans_worker_agent.capacity.slots import WorkerCapacity

BENCH_OWNER = -1
CPU = 'cpu'


def _card_keys_locked(capacity: 'WorkerCapacity', device: str) -> Tuple[str, ...]:
    """The keys a card's benchmark holds: the card (split), or every card of the slot (combined). Else ``()``."""
    profile = capacity._profile
    if device not in profile.card_keys:
        return ()
    return profile.card_keys if profile.gpu_mode == 'combined' else (device,)


def _same_card(left: str, right: str) -> bool:
    """The same key text, or the same readable PCI address (whatever its spelling)."""
    if left == right:
        return True
    address = key_address(left)
    return address is not None and address == key_address(right)


def _held_locked(capacity: 'WorkerCapacity', keys: Tuple[str, ...]) -> bool:
    return any(_same_card(held, key) for held in capacity._gpu_assignments for key in keys)


def hold(capacity: 'WorkerCapacity', device: str) -> Optional[tuple]:
    """Hold ``device`` for a benchmark, or return None and write nothing.

    Returns the held card keys, or ``('cpu',)``. None when the device is not in the profile, anything holds
    it (a job of either renderer, a retained owner, another benchmark; ``cpu``: also an Unreal job, since the CPU
    slot counts as taken while one holds a card), a slot rebuild is pending, or a benchmark's Blender could not
    be stopped (nothing runs again until a restart: a later release of the benchmark owner would free that
    run's device).
    """
    with capacity._lock:
        if rebuild.pending() or due.is_stuck():
            return None
        if device == CPU:
            if (capacity._profile.cpu_slot_count == 0 or capacity._cpu_slot_job_id is not None
                    or unreal_hold.cpu_taken_by_unreal_locked(capacity)):
                return None
            capacity._cpu_slot_job_id = BENCH_OWNER
            held = (CPU,)
        else:
            keys = _card_keys_locked(capacity, device)
            if not keys or _held_locked(capacity, keys):
                return None
            for key in keys:
                capacity._gpu_assignments[key] = BENCH_OWNER
            held = keys
        unreal_hold.mark_shared_locked(capacity, BENCH_OWNER)
        return held


def retained_blocks(capacity: 'WorkerCapacity', device: str) -> bool:
    """True while a retained owner (a render that would not die, restart-only) holds ``device`` (BM-3a)."""
    with capacity._lock:
        if device == CPU:
            owner = capacity._cpu_slot_job_id
            # a retained Unreal hold takes the CPU slot as taken for good, though the slot itself is free
            return (owner is not None and owner < BENCH_OWNER) or any(
                unreal_owner < BENCH_OWNER for unreal_owner in capacity._unreal_jobs)
        keys = _card_keys_locked(capacity, device)
        return any(owner < BENCH_OWNER and _same_card(held, key)
                   for held, owner in capacity._gpu_assignments.items() for key in keys)
