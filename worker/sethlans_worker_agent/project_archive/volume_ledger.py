# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One byte ledger per volume, shared by every cache on it (Blender scenes
SC-WK-6).

The Unreal cache and the Blender scene cache each keep their own index and
``CACHE_MAX`` budget, but the ``MIN_FREE`` check reads the free space of
the volume they live on. With a ledger per cache, two caches on one volume
could both reserve the same free bytes. ``VolumeLedger`` holds the two
volume-wide counters:

* ``in_flight_reserved``: bytes reserved but not yet written, by any cache
  on the volume;
* ``pending_trash``: bytes renamed to ``trash/`` and not yet deleted.

``for_root(root)`` returns the ledger of ``root``'s volume, keyed by
``os.stat(root).st_dev``, so both caches get the same object.

**Caches on the volume (shared eviction, D11).** ``recovery.recover``
registers each cache it opens (``register``), keyed by its root, so a
reopened cache replaces the old one; ``ArchiveCache.close`` unregisters it.
``others(cache)`` lists the other caches, which ``shared_eviction`` asks to
free idle entries. The registry holds weak references only.

**Lock order.** ``VolumeLedger.lock`` is a leaf: it is taken after a
cache's index lock, never before it, and no code takes a cache lock while
it holds a volume lock. A reservation's free-space read, its check and the
add of its bytes all happen under one hold of the volume lock, so the
check cannot interleave with another cache's reservation.
"""
import os
import threading
import weakref
from typing import Dict, List


class VolumeLedger:
    """Volume-wide counters; ``*_locked`` methods assume ``lock`` is held."""

    def __init__(self) -> None:
        self.lock = threading.Lock()  # leaf: after a cache's index lock, never before it
        self._reserved = 0
        self._pending = 0
        self._caches = weakref.WeakValueDictionary()  # root key -> ArchiveCache (guarded by lock)

    # -- under self.lock ---------------------------------------------------
    def reserved_locked(self) -> int:
        return self._reserved

    def add_reserved_locked(self, amount: int) -> None:
        self._reserved = max(self._reserved + int(amount), 0)

    # -- taking self.lock --------------------------------------------------
    @property
    def in_flight_reserved(self) -> int:
        with self.lock:
            return self._reserved

    @property
    def pending_trash(self) -> int:
        with self.lock:
            return self._pending

    def add_reserved(self, amount: int) -> None:
        with self.lock:
            self.add_reserved_locked(amount)

    def set_reserved(self, amount: int) -> None:
        """Tests only: put the counter at ``amount``."""
        with self.lock:
            self._reserved = max(int(amount), 0)

    def add_pending(self, amount: int) -> None:
        """Add (or, negative, remove) pending-trash bytes; never below 0."""
        with self.lock:
            self._pending = max(self._pending + int(amount), 0)

    def set_pending(self, amount: int) -> None:
        """Tests only: put the counter at ``amount``."""
        with self.lock:
            self._pending = max(int(amount), 0)

    # -- caches on this volume (D11) ------------------------------------------
    def register(self, cache) -> None:
        """Add ``cache`` (replacing an older cache of the same root)."""
        key = _root_key(cache.layout.root)
        with self.lock:
            self._caches[key] = cache

    def unregister(self, cache) -> None:
        key = _root_key(cache.layout.root)
        with self.lock:
            if self._caches.get(key) is cache:
                del self._caches[key]

    def others(self, cache) -> List:
        """The other caches registered on this volume (a snapshot; no cache lock is taken)."""
        with self.lock:
            return [other for other in self._caches.values() if other is not cache]


def _root_key(root) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(root)))


_registry: Dict[int, VolumeLedger] = {}
_registry_lock = threading.Lock()  # leaf; never held while a volume or cache lock is taken


def for_root(root) -> VolumeLedger:
    """The shared ledger of ``root``'s volume (``st_dev``); raises ``OSError`` if ``root`` is missing."""
    device = os.stat(os.fspath(root)).st_dev
    with _registry_lock:
        ledger = _registry.get(device)
        if ledger is None:
            ledger = _registry[device] = VolumeLedger()
        return ledger


def reset_for_tests() -> None:
    with _registry_lock:
        _registry.clear()
