# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The cross-process lock of the worker's ``config.json`` (worker management WM-ID-1).

The worker's config store and the manager (which writes the local worker's
``config.json``) take the same advisory lock on the sidecar file
``config.json.lock``, so a manager write and a worker write never overlap.
``fcntl.flock`` on POSIX, ``msvcrt.locking`` on one byte on Windows, taken
non-blocking and polled until the deadline. Stdlib only, so the manager and
launcher bundles can import it.
"""
import os
import time
from pathlib import Path

from shared.restrict_folder import ensure_restricted_dir

LOCK_TIMEOUT_SECONDS = 5.0
LOCK_FILE_NAME = "config.json.lock"
_LOCK_POLL_INTERVAL = 0.05


class ConfigLockTimeoutError(RuntimeError):
    """Raised when the cross-process config lock cannot be acquired."""


def lock_path_for(config_json_path) -> Path:
    """The lock file next to ``config_json_path``: ``<same folder>/config.json.lock``."""
    return Path(config_json_path).parent / LOCK_FILE_NAME


class CrossProcessLock:
    """Acquire an advisory file lock on the sidecar lockfile."""

    def __init__(self, lockfile: Path, timeout: float = LOCK_TIMEOUT_SECONDS):
        self._lockfile = lockfile
        self._timeout = timeout
        self._fh = None

    def _prepare_dir(self) -> None:
        """Make the lock file's folder, owner-only when this call creates it (whoever gets there first)."""
        ensure_restricted_dir(self._lockfile.parent)

    def __enter__(self) -> "CrossProcessLock":
        self._prepare_dir()
        self._fh = open(self._lockfile, "a+b")
        deadline = time.monotonic() + self._timeout
        try:
            if os.name == "nt":
                self._acquire_windows(deadline)
            else:
                self._acquire_posix(deadline)
        except BaseException:
            self._fh.close()
            self._fh = None
            raise
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self._fh is not None:
                self._release()
        finally:
            if self._fh is not None:
                try:
                    self._fh.close()
                except OSError:
                    pass
                self._fh = None

    def _release(self) -> None:
        if os.name == "nt":
            try:
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            try:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass

    def _acquire_posix(self, deadline: float) -> None:
        import fcntl
        while True:
            try:
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ConfigLockTimeoutError("Timed out acquiring config file lock")
                time.sleep(_LOCK_POLL_INTERVAL)

    def _acquire_windows(self, deadline: float) -> None:
        import msvcrt
        while True:
            try:
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise ConfigLockTimeoutError("Timed out acquiring config file lock")
                time.sleep(_LOCK_POLL_INTERVAL)
