# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Copy of the pinned archive from the share (Unreal foundation FR-PA-2,
FR-PA-4, FR-PA-5).

``copy_archive(unc, dest_dir, pin, ...)``:

* **Read-only.** The share file is opened only for reading (and
  ``os.stat``); nothing writes, renames, deletes or touches a share path.
* **Never on the job thread** (UL-SH-6). Everything that touches the share
  runs on daemon threads (``stream_worker``), so a dead share never holds up
  a cancel.
* **Pre-copy.** ``os.stat(follow_symlinks=False)`` first: a reparse point
  or non-regular file is refused. Where the share is a local folder
  (``share_files.ShareFile``) the file is found and opened here instead, once,
  and its size and kind come from that descriptor. ``st_size >
  MAX_ARCHIVE_GB`` raises ``ArchiveTooLargeError`` before any byte is read,
  then the job thread takes the stage-A budget (``reserve(st_size)``).
* **Stream.** A daemon **copy thread** streams 8 MiB
  chunks into ``downloads/<uuid>.zip.part`` while hashing; each written
  chunk is consumed from the reservation (Conc R2-L4). More bytes than the
  pre-copy ``st_size`` abort with "archive grew during copy".
* **Waiting.** Cancel, shutdown, the deadline and a stall of
  ``COPY_STALL_SECONDS`` (``ShareStallError``) abandon the copy at once;
  the copy thread deletes its ``.part`` when its blocked read returns.
* **Completion.** The copy thread re-stats the source: a size or ``st_mtime_ns``
  change raises ``ArchiveChangedError``; the local size must equal the
  source size; the SHA-256 must equal the pin (``ArchivePinMismatchError``).
  On any error the ``.part`` is deleted.

Tests copy from a local path through the keyword-only ``share_validator``;
production callers pass none (the default re-validates the UNC path, and
``share_files.target`` says how it is opened on this computer).
"""
import hashlib
import logging
import os
import stat
import time
import uuid
from pathlib import Path
from typing import Callable, Optional, Tuple

from sethlans_worker_agent import share_files
from sethlans_worker_agent.project_archive import fs_safe, stream_worker
from sethlans_worker_agent.project_archive.abort import NEVER, Abort
from sethlans_worker_agent.project_archive.entry_record import CopiedArchive, SourceInfo  # noqa: F401 - re-exported
from sethlans_worker_agent.project_archive.errors import (
    ArchiveChangedError, ArchiveError, ArchivePinMismatchError, ArchiveTooLargeError, ShareUnavailableError,
)

logger = logging.getLogger(__name__)

CHUNK = 8 * 1024 * 1024


def default_share_validator(path) -> share_files.Target:
    """Production validator: the resolved path must pass FR-MU-6 again."""
    return share_files.target(path)


def _open_rb(path):
    return open(path, 'rb')


def _remove(path: Path) -> None:
    try:
        os.unlink(fs_safe.long_path(path))
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Could not delete partial archive copy %s: %s", path, exc)


def _read(src, chunk: int) -> bytes:
    try:
        return src.read(chunk)
    except OSError as exc:
        raise ShareUnavailableError("reading the archive from the share failed: "
                                    f"{share_files.error_text(exc)}") from exc


class _TextSource:
    """An archive opened by the text of its path (UNC on Windows, a local file in the tests)."""

    def __init__(self, path: str, opener: Callable):
        self._path, self._opener = path, opener

    def examine(self) -> os.stat_result:
        st = self.again()
        if fs_safe.is_reparse(st):
            raise ArchiveError("The archive path on the share is a symlink or junction.")
        if not stat.S_ISREG(st.st_mode):
            raise ArchiveError("The archive path on the share is not a regular file.")
        return st

    def again(self) -> os.stat_result:
        try:
            return os.stat(self._path, follow_symlinks=False)
        except OSError as exc:
            raise ShareUnavailableError("the archive on the share cannot be read: "
                                        f"{share_files.error_text(exc)}") from exc

    def take(self):
        try:
            return self._opener(self._path)
        except OSError as exc:
            raise ShareUnavailableError("opening the archive on the share failed: "
                                        f"{share_files.error_text(exc)}") from exc

    def close_aside(self) -> None:
        """Nothing is open before ``take``."""


def _source(target: share_files.Target, opener: Callable):
    return share_files.ShareFile(target) if isinstance(target, share_files.SharePath) else _TextSource(target, opener)


def _examine_target(source):
    """Stream thread: find, open (where the share is a folder) and check the archive."""
    def target(_job: stream_worker.StreamJob) -> os.stat_result:
        try:
            return source.examine()
        except share_files.ShareNameError as exc:
            raise ArchiveError(f"The archive path on the share {exc}") from exc
    return target


def _copy_target(source, part: Path, size: int, chunk: int, reservation):
    """The copy thread's work: the SHA-256 of the copied bytes and the source's state after the copy."""
    def target(job: stream_worker.StreamJob) -> Tuple[str, Optional[os.stat_result]]:
        digest, total = hashlib.sha256(), 0
        src = source.take()
        try:
            with src, open(fs_safe.long_path(part), 'xb') as out:
                while not job.is_abandoned():
                    data = _read(src, chunk)
                    if job.is_abandoned() or not data:
                        break
                    if total + len(data) > size:
                        raise ArchiveChangedError("archive grew during copy")
                    out.write(data)
                    digest.update(data)
                    total += len(data)
                    reservation.consume(len(data))
                    job.progress(total)
                return digest.hexdigest(), None if job.is_abandoned() else source.again()
        except OSError as exc:  # share-side errors are already ShareUnavailableError
            raise ArchiveError(f"writing the local archive copy failed: {exc}") from exc
    return target


def _finish(part: Path, sha256: str, before: os.stat_result, after: os.stat_result, pin: str) -> None:
    if after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns:
        raise ArchiveChangedError("archive changed during copy")
    local = fs_safe.lstat(part).st_size
    if local != before.st_size:
        raise ArchiveChangedError(f"archive copy has {local} bytes, the share file {before.st_size}")
    if sha256 != pin:
        raise ArchivePinMismatchError(pin, sha256)


def copy_archive(unc, dest_dir, pin: str, abort: Abort = NEVER, *, max_bytes: int,
                 stall_seconds: float, reserve: Callable[[int], object],
                 share_validator: Callable = default_share_validator,
                 opener: Callable = _open_rb, clock: Callable[[], float] = time.monotonic,
                 poll_seconds: float = 1.0, chunk: int = CHUNK) -> CopiedArchive:
    """Copy and pin-check the share archive ``unc`` into ``dest_dir``; see the module docstring."""
    try:
        source = _source(share_validator(unc), opener)
    except ValueError as exc:
        raise ArchiveError(f"Invalid archive path: {exc}") from exc
    waiting = dict(abort=abort, stall_seconds=stall_seconds, poll_seconds=poll_seconds, clock=clock)
    try:
        before = stream_worker.run(_examine_target(source), what='opening the archive', cleanup=source.close_aside,
                                   **waiting)
        if before.st_size > max_bytes:
            raise ArchiveTooLargeError(f"Archive is {before.st_size} bytes, above the {max_bytes}-byte limit "
                                       "(SETHLANS_UNREAL_MAX_ARCHIVE_GB).")
        return _copy(source, before, str(unc), Path(dest_dir), pin, reserve, chunk, waiting)
    finally:
        source.close_aside()


def _copy(source, before: os.stat_result, unc: str, dest_dir: Path, pin: str, reserve, chunk: int,
          waiting: dict) -> CopiedArchive:
    reservation = reserve(before.st_size)
    part = dest_dir / f"{uuid.uuid4().hex}.zip.part"
    try:
        # The worker (or the abandon) removes the part on every failure inside run().
        sha256, after = stream_worker.run(
            _copy_target(source, part, before.st_size, chunk, reservation), what='copying the archive',
            cleanup=lambda: _remove(part), **waiting)
        try:
            _finish(part, sha256, before, after, pin)
            share_files.prove_folder(source)
        except BaseException:
            _remove(part)
            raise
    finally:
        reservation.release()
    return CopiedArchive(path=part, sha256=sha256, size=before.st_size,
                         source=SourceInfo(unc=unc, size=before.st_size, mtime_ns=before.st_mtime_ns))
