# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Byte ledger of one cache (Unreal foundation FR-PA-11; Blender scenes
SC-WK-6).

The per-cache fields are guarded by the cache's **index lock**; the
volume-wide ones live in the cache's ``VolumeLedger`` (shared by every cache
on the volume) under its own leaf lock, taken after the index lock.

* ``pristine_total`` (cache): sizes of ``ready`` + ``quarantined`` entries;
* ``in_flight_populate`` (cache): declared bytes of populates not yet
  published (Conc C8);
* ``in_flight_reserved`` (volume): bytes reserved **but not yet written**.
  The copy, extract and working-copy loops call ``Reservation.consume(n)``
  for every ``n`` bytes they write, and ``release()`` returns the
  remainder. Written bytes already show in ``disk_usage().free``, so
  keeping them reserved would count them twice (Conc R2-L4);
* ``pending_trash`` (volume): bytes renamed to ``trash/`` and not yet
  deleted.

A reservation of ``required`` bytes fits when
``free - in_flight_reserved - required >= min_free``; a populate also
needs ``pristine_total + in_flight_populate + declared <= cache_max``.
"""
import threading
from typing import Optional

from sethlans_worker_agent.project_archive.volume_ledger import VolumeLedger


class ByteLedger:
    """Per-cache counters plus the shared ``volume``; a private volume when none is given."""

    def __init__(self, pristine_total: int = 0, in_flight_reserved: int = 0, pending_trash: int = 0,
                 in_flight_populate: int = 0, volume: Optional[VolumeLedger] = None):
        self.pristine_total = pristine_total
        self.in_flight_populate = in_flight_populate
        self.volume = volume if volume is not None else VolumeLedger()
        if in_flight_reserved:
            self.volume.add_reserved(in_flight_reserved)
        if pending_trash:
            self.volume.add_pending(pending_trash)

    @property
    def in_flight_reserved(self) -> int:
        return self.volume.in_flight_reserved

    @in_flight_reserved.setter
    def in_flight_reserved(self, value: int) -> None:
        self.volume.set_reserved(value)

    @property
    def pending_trash(self) -> int:
        return self.volume.pending_trash

    @pending_trash.setter
    def pending_trash(self, value: int) -> None:
        self.volume.set_pending(value)

    def disk_fits(self, free: int, required: int, min_free: int) -> bool:
        """Takes the volume lock; ``eviction`` uses ``disk_fits_locked`` inside its own hold."""
        with self.volume.lock:
            return self.disk_fits_locked(free, required, min_free)

    def disk_fits_locked(self, free: int, required: int, min_free: int) -> bool:
        return free - self.volume.reserved_locked() - required >= min_free

    def cache_fits(self, populate_bytes: Optional[int], cache_max: int) -> bool:
        if populate_bytes is None:
            return True
        return self.pristine_total + self.in_flight_populate + populate_bytes <= cache_max


class Reservation:
    """Reserved-but-unwritten bytes; ``consume`` as bytes land, ``release`` the rest.

    A populate reservation also holds ``populate`` bytes against
    ``CACHE_MAX`` until it is released (after the publish has added them to
    ``pristine_total``), so two concurrent populates cannot both fit.
    ``lock`` is the cache's index lock; the volume lock is taken inside it.
    """

    def __init__(self, lock: threading.Lock, ledger: ByteLedger, amount: int, populate: int = 0):
        self._lock = lock
        self._ledger = ledger
        self._remaining = max(int(amount), 0)
        self._populate = max(int(populate), 0)
        self.amount = self._remaining

    @property
    def remaining(self) -> int:
        with self._lock:
            return self._remaining

    def consume(self, written: int) -> None:
        with self._lock:
            take = min(max(int(written), 0), self._remaining)
            self._remaining -= take
            self._ledger.volume.add_reserved(-take)

    def release(self) -> None:
        with self._lock:
            self._ledger.volume.add_reserved(-self._remaining)
            self._ledger.in_flight_populate -= self._populate
            self._remaining = self._populate = 0

    def __enter__(self) -> 'Reservation':
        return self

    def __exit__(self, *exc) -> None:
        self.release()


class NullReservation:
    """A zero-byte reservation (nothing to write)."""
    amount = 0
    remaining = 0

    def consume(self, written: int) -> None:
        pass

    def release(self) -> None:
        pass

    def __enter__(self) -> 'NullReservation':
        return self

    def __exit__(self, *exc) -> None:
        pass
