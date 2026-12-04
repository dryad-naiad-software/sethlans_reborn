# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Disk-budget reservations with LRU eviction (Unreal foundation FR-PA-11),
shared eviction across the caches of a volume (Blender scenes SC-WK-6,
D11) and age eviction (SC-WK-6).

``reserve(cache, required, populate_bytes=None)``:

1. Under the index lock and, inside it, **one** hold of the volume
   ledger's lock (UC3-4): read ``disk_usage().free`` (a local call); if
   ``free - in_flight_reserved - required >= MIN_FREE`` (and, for a
   populate, ``pristine_total + in_flight_populate + populate_bytes <=
   CACHE_MAX``) the bytes are reserved at once. Otherwise the victims are
   chosen in the same hold: LRU (``last_used``) entries with refcount 0
   until their recorded sizes would make it fit. ``in_flight_reserved`` is
   the volume's: every cache on the volume reserves against the same free
   bytes (SC-WK-6).
2. If even all of this cache's idle entries are not enough for the free
   disk (``CACHE_MAX`` is met), and the other caches on the volume hold
   enough idle bytes to cover the rest (``shared_eviction``), every idle
   entry of this cache is chosen and the other caches are asked afterwards.
   Otherwise nothing is evicted.
3. Still under the index lock the victims are marked ``evicting`` and
   dropped from the index; outside it they are renamed to ``trash/`` and
   deleted **synchronously**; a failed delete keeps its bytes in
   ``pending_trash`` and is retried by later reservations.
4. With no cache lock held, ``shared_eviction.evict_idle_for`` has the
   other caches free the shortfall from their own idle entries, oldest
   first, each under its own index lock (no code holds two cache locks).
5. ``free`` is read **once** more and the check repeated; if it still does
   not fit, ``InsufficientDiskError`` is raised with the figures of that
   last read (need, free, ``MIN_FREE``, reserved, ``CACHE_MAX``; #441).

Eviction is never decided on an unchanged ``free`` value, so it cannot
over-evict. Callers hold at most their own populate lock (FR-PA-10).

``evict_older_than(cache, seconds)`` removes idle ``ready`` entries whose
``last_used`` is older than ``seconds``; ``0`` turns it off.
"""
from typing import List, Optional, Tuple

from sethlans_worker_agent.project_archive import shared_eviction
from sethlans_worker_agent.project_archive.cache import ArchiveCache, Entry
from sethlans_worker_agent.project_archive.errors import InsufficientDiskError
from sethlans_worker_agent.project_archive.ledger import NullReservation, Reservation


def _fits_locked(cache: ArchiveCache, free: int, required: int, populate_bytes: Optional[int]) -> bool:
    """Index lock and volume lock held."""
    ledger = cache.ledger
    return (ledger.disk_fits_locked(free, required, cache.limits.min_free_bytes)
            and ledger.cache_fits(populate_bytes, cache.limits.cache_max_bytes))


def _select_victims_locked(cache: ArchiveCache, free: int, reserved: int, required: int,
                           populate_bytes: Optional[int], others_idle: int = 0) -> Tuple[List[Entry], bool]:
    """``(victims, ask_others)``; index lock and volume lock held."""
    ledger, limits = cache.ledger, cache.limits
    chosen: List[Entry] = []
    freed, cache_ok = 0, populate_bytes is None
    for entry in cache.lru_candidates_locked():
        chosen.append(entry)
        freed += entry.size_bytes
        disk_ok = free + freed - reserved - required >= limits.min_free_bytes
        cache_ok = (populate_bytes is None
                    or ledger.pristine_total + ledger.in_flight_populate - freed + populate_bytes
                    <= limits.cache_max_bytes)
        if disk_ok and cache_ok:
            return chosen, False
    if not chosen:
        cache_ok = ledger.cache_fits(populate_bytes, limits.cache_max_bytes)
    short = reserved + required + limits.min_free_bytes - free - freed
    if cache_ok and 0 < short <= others_idle:
        return chosen, True  # D11: all of this cache's idle entries, then the other caches'
    return [], False


def _new_reservation_locked(cache: ArchiveCache, required: int, populate_bytes: Optional[int]) -> Reservation:
    """Index lock and volume lock held."""
    populate = populate_bytes or 0
    cache.ledger.volume.add_reserved_locked(required)
    cache.ledger.in_flight_populate += populate
    return Reservation(cache.lock, cache.ledger, required, populate)


def _plan_locked(cache: ArchiveCache, required: int, populate_bytes: Optional[int], others_idle: int):
    """``(reservation, victims, ask_others)``; index lock held, one hold of the volume lock (UC3-4)."""
    volume = cache.ledger.volume
    with volume.lock:
        free = cache.free_bytes()
        if _fits_locked(cache, free, required, populate_bytes):
            return _new_reservation_locked(cache, required, populate_bytes), [], False
        victims, ask_others = _select_victims_locked(cache, free, volume.reserved_locked(), required,
                                                     populate_bytes, others_idle)
    return None, victims, ask_others


def _last_try_locked(cache: ArchiveCache, required: int, populate_bytes: Optional[int]):
    """``(reservation, None)`` or ``(None, InsufficientDiskError figures)``; index lock held."""
    ledger, limits = cache.ledger, cache.limits
    with ledger.volume.lock:
        free = cache.free_bytes()
        if _fits_locked(cache, free, required, populate_bytes):
            return _new_reservation_locked(cache, required, populate_bytes), None
        return None, {
            'free': free, 'min_free': limits.min_free_bytes, 'reserved': ledger.volume.reserved_locked(),
            'budget': limits.cache_max_bytes, 'cache_used': ledger.pristine_total + ledger.in_flight_populate,
            'cache_full': ledger.disk_fits_locked(free, required, limits.min_free_bytes),
        }


def reserve(cache: ArchiveCache, required: int, *, populate_bytes: Optional[int] = None):
    """Reserve ``required`` bytes (evicting if needed); raises ``InsufficientDiskError``.

    ``free`` is read, checked and the victims chosen under one hold of the
    volume lock inside the index lock, so they cannot interleave with another
    reservation of this or any other cache on the volume (Conc C8, SC-WK-6).
    """
    required = max(int(required), 0)
    if required == 0 and populate_bytes is None:
        return NullReservation()
    cache.retry_pending_trash()
    others_idle = shared_eviction.other_idle_bytes(cache)  # no cache lock held here
    with cache.lock:
        reservation, victims, ask_others = _plan_locked(cache, required, populate_bytes, others_idle)
        if reservation is not None:
            return reservation
        removals = cache.begin_eviction_locked(victims)
    if removals:
        cache.dispose(removals)
    if ask_others:
        shared_eviction.evict_idle_for(cache, required)
    with cache.lock:
        reservation, figures = _last_try_locked(cache, required, populate_bytes)
    if reservation is not None:
        return reservation
    raise InsufficientDiskError(max(required, populate_bytes or 0), **figures)


def evict_older_than(cache: ArchiveCache, seconds: float) -> int:
    """Remove idle entries unused for more than ``seconds`` (0: off); returns how many went."""
    if not seconds or seconds <= 0:
        return 0
    with cache.lock:
        victims = cache.idle_older_than_locked(cache.now() - seconds)
        removals = cache.begin_eviction_locked(victims)
    if removals:
        cache.dispose(removals)
    return len(removals)
