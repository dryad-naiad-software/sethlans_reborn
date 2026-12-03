# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Eviction across the caches of one volume (Blender scenes SC-WK-6, D11;
Unreal review UC3-1).

The Unreal cache and the Blender scene cache sit on one volume by default.
When ``eviction.reserve`` in one cache has run out of its own idle entries
and still does not fit, it releases its own index lock and calls
``evict_idle_for(cache, required)``. Each **other** cache registered on the
same ``VolumeLedger`` then evicts its own idle entries, oldest ``last_used``
first, until the shortfall is freed or none is left:

* only ``ready`` entries with refcount 0 go (``lru_candidates_locked``);
  an entry in use, including a quarantined entry still held, never does,
  and neither does one whose populate lock is held (being filled);
* only caches whose owner lock this process holds are asked;
* the other cache is worked on under its **own** index lock, with the
  volume lock (a leaf) nested inside it for the free-space read, the check
  and the choice (UC3-4). No code holds two cache locks at once.

``other_idle_bytes(cache)`` is the size of the other caches' idle entries;
``reserve`` uses it to decide whether evicting its own idle entries can help.
"""
import logging
from typing import List

from sethlans_worker_agent.project_archive import owner_lock
from sethlans_worker_agent.project_archive.cache import ArchiveCache, Entry

logger = logging.getLogger(__name__)


def _others(cache: ArchiveCache) -> List[ArchiveCache]:
    """The other caches on ``cache``'s volume that this process owns (no lock held)."""
    return [other for other in cache.ledger.volume.others(cache)
            if owner_lock.held_for_process(other.layout.root)]


def _idle(other: ArchiveCache, busy) -> List[Entry]:
    """Index lock of ``other`` held: idle entries, oldest first, none being filled."""
    return [entry for entry in other.lru_candidates_locked() if entry.sha256 not in busy]


def other_idle_bytes(cache: ArchiveCache) -> int:
    """Bytes the other caches on the volume could free (one cache lock at a time)."""
    total = 0
    for other in _others(cache):
        busy = other.populate_locks.pins()
        with other.lock:
            total += sum(entry.size_bytes for entry in _idle(other, busy))
    return total


def _choose_locked(cache: ArchiveCache, other: ArchiveCache, required: int, busy) -> List[Entry]:
    """``other``'s index lock held: read, check and choose under one volume-lock hold (UC3-4)."""
    volume = cache.ledger.volume
    with volume.lock:
        short = volume.reserved_locked() + required + cache.limits.min_free_bytes - cache.free_bytes()
        chosen: List[Entry] = []
        for entry in _idle(other, busy):
            if short <= 0:
                break
            chosen.append(entry)
            short -= entry.size_bytes
    return chosen


def evict_idle_for(cache: ArchiveCache, required: int) -> int:
    """Ask the other caches on the volume to free room for ``required`` bytes; returns entries removed.

    The caller holds no cache lock.
    """
    removed = 0
    for other in _others(cache):
        busy = other.populate_locks.pins()
        with other.lock:
            removals = other.begin_eviction_locked(_choose_locked(cache, other, required, busy))
        if not removals:
            continue
        other.dispose(removals)
        removed += len(removals)
        logger.info("Removed %d idle %s entr%s to make room for the %s.", len(removals), other.name,
                    'y' if len(removals) == 1 else 'ies', cache.name)
    return removed
