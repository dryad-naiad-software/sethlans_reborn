# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Single owner per cache directory (Unreal foundation FR-WC-6; Blender
scenes SC-WK-1).

Before recovery the worker takes an exclusive, non-blocking OS lock on
``<cache dir>/.owner.lock`` and holds it for the process lifetime (the
``msvcrt.locking`` / ``fcntl.flock`` pattern of ``config_store/io.py``):
the Unreal cache when Unreal is enabled, and the Blender scene cache. If it
is unavailable, that cache is disabled with ``OWNER_LOCK_REASON`` and its
recovery does not run.

The process keeps **one lock per folder**, keyed by
``normcase(realpath(path))``: ``acquire_for_process(path)`` and
``held_for_process(path)`` act on that folder only, so the Unreal cache and
the scene cache never share one lock. Two locked folders may not contain
each other.

The lock protects the cache, not the manager's view: two worker
processes for one hostname are unsupported regardless (FR-RT-12).

Both lock flavors conflict between two open handles in the same process
too, so ``try_acquire`` on a second ``OwnerLock`` for the same directory
fails while the first is held.
"""
import logging
import os
import threading
from pathlib import Path
from typing import Dict

logger = logging.getLogger(__name__)

LOCK_FILENAME = '.owner.lock'
OWNER_LOCK_REASON = "cache dir in use by another worker process"


class OwnerLock:
    """Exclusive lock on ``<cache_dir>/.owner.lock``; idempotent ``release``."""

    def __init__(self, cache_dir) -> None:
        self.path = Path(cache_dir) / LOCK_FILENAME
        self._fh = None
        self._mutex = threading.Lock()  # leaf lock; guards _fh

    @property
    def held(self) -> bool:
        with self._mutex:
            return self._fh is not None

    def try_acquire(self) -> bool:
        """Take the lock without blocking. True on success (or if already held)."""
        with self._mutex:
            if self._fh is not None:
                return True
            handle = open(self.path, 'a+b')
            try:
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                return False
            self._fh = handle
            return True

    def release(self) -> None:
        with self._mutex:
            handle, self._fh = self._fh, None
        if handle is None:
            return
        try:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()


_process_locks: Dict[str, OwnerLock] = {}  # folder key -> its held lock (Blender scenes SC-WK-1)
_process_lock_guard = threading.Lock()  # leaf lock


def folder_key(cache_dir) -> str:
    """``normcase(realpath(cache_dir))``: one key per folder, whatever the spelling."""
    return os.path.normcase(os.path.realpath(os.fspath(cache_dir)))


def _nested(a: str, b: str) -> bool:
    """True when folder key ``a`` lies inside ``b`` or ``b`` inside ``a`` (not equal)."""
    try:
        common = os.path.commonpath([a, b])
    except ValueError:  # different drives
        return False
    return a != b and common in (a, b)


def acquire_for_process(cache_dir) -> bool:
    """Take (once) and keep the process-lifetime owner lock on ``cache_dir``.

    One lock per folder: the Unreal cache and the Blender scene cache each
    hold their own. A folder that contains, or lies inside, another locked
    folder is refused.
    """
    key = folder_key(cache_dir)
    with _process_lock_guard:
        held = _process_locks.get(key)
        if held is not None and held.held:
            return True
        clash = next((other for other in _process_locks if _nested(key, other)), None)
        if clash is not None:
            logger.error("Cache folder %s and the locked cache folder %s contain each other.", cache_dir, clash)
            return False
        lock = OwnerLock(cache_dir)
        try:
            ok = lock.try_acquire()
        except OSError as exc:
            logger.error("Could not open the cache owner lock %s: %s", lock.path, exc)
            return False
        if ok:
            _process_locks[key] = lock
        else:
            logger.error("Cache dir %s is in use by another worker process.", cache_dir)
        return ok


def held_for_process(cache_dir) -> bool:
    """True when this process holds the owner lock on ``cache_dir`` itself (recovery step 0)."""
    key = folder_key(cache_dir)
    with _process_lock_guard:
        lock = _process_locks.get(key)
    return lock is not None and lock.held


def release_for_process(cache_dir=None) -> None:
    """Release the lock on ``cache_dir``, or every lock when None (tests; the OS releases them at exit)."""
    with _process_lock_guard:
        if cache_dir is None:
            locks = list(_process_locks.values())
            _process_locks.clear()
        else:
            lock = _process_locks.pop(folder_key(cache_dir), None)
            locks = [lock] if lock is not None else []
    for lock in locks:
        lock.release()
