# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The benchmark gate of the capacity (BM-10): a device takes no Blender job until its benchmark has passed.

``WorkerCapacity.set_cleared(sig, keys)`` stores the devices cleared by the latest heartbeat answer
together with the settings signature they were matched with. ``cleared_locked`` returns them only while
the live profile still has that signature, so a slot rebuild empties the gate at once and no claim is
made on an old profile's clearance. Nothing is cleared before the first answer.

Functions taking a ``WorkerCapacity``, in the style of ``unreal_hold``; the ``_locked`` ones need
``capacity._lock``. A running job is never stopped by the gate, and Unreal jobs and the benchmark's own
hold (``bench_hold``) do not use it.
"""
from typing import TYPE_CHECKING, FrozenSet, Iterable

from sethlans_worker_agent.benchmark import due

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sethlans_worker_agent.capacity.slots import WorkerCapacity

NOTHING: FrozenSet[str] = frozenset()


def set_cleared(capacity: 'WorkerCapacity', sig: str, keys: Iterable[str]) -> None:
    """Replace the cleared pair under ``_lock``."""
    with capacity._lock:
        capacity._cleared = (sig, frozenset(keys))


def cleared_locked(capacity: 'WorkerCapacity') -> FrozenSet[str]:
    """The cleared device keys (``cpu`` and card keys) while the profile's signature is the stored one."""
    sig, keys = capacity._cleared
    if not keys or due.settings_signature(capacity._profile) != sig:
        return NOTHING
    return keys
