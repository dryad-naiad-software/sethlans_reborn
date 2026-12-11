# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Writing the project zip to the share so the worker accepts it (UP-ZIP-3).

``write(walk, share_folder, upload_folder, stem, ...)`` writes ``<upload folder>/<stem>-<UTC
yyyymmdd-hhmmss>-<8 hex>.zip`` below the share folder:

- the target is opened without following a link (``share_target``); the zip is written to
  ``<name>.part`` created with ``O_EXCL``, and ``on_part(path)`` is called as soon as it exists;
- ``zipfile`` writes to a sink that offers only ``write``, ``flush`` and ``tell`` and hashes every byte, so
  it writes data descriptors and never seeks back, and the SHA-256 is ready when the file closes;
- each entry is a regular file (mode ``0644``, Unix) dated as walked (clamped to 1980-2107), no folder
  entries; ``ZIP_DEFLATED`` level 1, copied in 1 MiB chunks;
- after each entry, one of 1 MiB or more deflated over 200 times deletes the ``.part`` and starts again with
  that entry ``ZIP_STORED``; a running total (from 1 MiB of file bytes on) over 100 starts again with the entries
  written so far whose own ratio is over 100 stored (the final total is always checked); at most two restarts;
- each file's size and modification time are read again after it is written; any change fails the send;
- the written file is read back with the ``zip_scan`` mirror, then published (``share_target.publish``).
"""

import datetime
import hashlib
import os
import secrets
import stat
import time
import zipfile
from dataclasses import dataclass

from . import share_target, zip_names
from .errors import AddonError, Cancelled
from .rules import validate_share_relpath
from .zip_scan import DEFAULT_MAX_UNCOMPRESSED, REFUSED_TEXT, ZipRefused, precheck, scan

CHUNK_SIZE = 1024 * 1024
PROGRESS_EVERY = 8 * 1024 * 1024
ENTRY_RATIO_LIMIT = 200
ENTRY_RATIO_MIN_BYTES = 1024 * 1024
TOTAL_RATIO_LIMIT = 100
RESTARTS = 2
COMPRESS_LEVEL = 1
UNIX = 3
FILE_MODE = (stat.S_IFREG | 0o644) << 16
FIRST_YEAR, LAST_YEAR = 1980, 2107
EARLIEST, LATEST = (1980, 1, 1, 0, 0, 0), (2107, 12, 31, 23, 59, 58)
CHANGED_TEXT = "{count} files changed while zipping. Wait until saving is done and send again."
UNREADABLE_TEXT = "A file could not be read for the zip: {name}."
RATIO_TEXT = "The zip of the project could not be made within the farm's compression limits."
_OPEN_FLAGS = (os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
               | getattr(os, 'O_NONBLOCK', 0))
STEM_TEXT = "The project name cannot be used in the zip's file name: {reason}."


@dataclass(frozen=True)
class Written:
    archive_path: str
    file_name: str
    sha256: str
    size: int


class _HashingSink:
    """What ``zipfile`` writes to: ``write``, ``flush`` and ``tell`` only (so no seeking back), hashing every byte."""

    def __init__(self, handle):
        self._handle = handle
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data):
        self.digest.update(data)
        self._handle.write(data)
        self.size += len(data)
        return len(data)

    def flush(self):
        self._handle.flush()

    def tell(self):
        return self.size


class _Restart(Exception):
    """The pass breaks a ratio rule: write again with ``names`` stored."""

    def __init__(self, names):
        super().__init__()
        self.names = names


def zip_date(mtime_ns):
    """The six-field zip date of a modification time, clamped to what a zip can hold."""
    seconds = mtime_ns // 1_000_000_000
    if seconds < 0:  # Windows cannot convert a date before 1970
        return EARLIEST
    try:
        moment = time.localtime(seconds)
    except (OverflowError, OSError, ValueError):
        return LATEST
    if moment.tm_year < FIRST_YEAR:
        return EARLIEST
    return LATEST if moment.tm_year > LAST_YEAR else tuple(moment[:6])


def _info(entry, stored):
    info = zipfile.ZipInfo(entry.arcname, zip_date(entry.mtime_ns))
    info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    info._compresslevel = COMPRESS_LEVEL  # ZipFile.open() takes the level from the ZipInfo it is given
    info.create_system = UNIX
    info.external_attr = FILE_MODE
    info.file_size = entry.size  # lets zipfile choose Zip64 for a large file before it is written
    return info


class _Pass:
    """One pass over the entries into one zip; a ratio breach raises ``_Restart`` with the names to store."""

    def __init__(self, walk, sink, forced, cancel, progress):
        self.walk, self.sink, self.forced = walk, sink, forced
        self.cancel, self.progress = cancel, progress
        self.total = sum(entry.size for entry in walk.entries)
        self.done = self.reported = self.changed = 0
        self.raw = self.packed = 0
        self.wide = []  # deflated entries whose own ratio is over the total limit: what a total breach stores

    def run(self):
        with zipfile.ZipFile(self.sink, 'w', allowZip64=True, strict_timestamps=False,
                             compresslevel=COMPRESS_LEVEL) as zf:
            for entry in self.walk.entries:
                self.entry(zf, entry, entry.arcname in self.forced)
        if self.raw > TOTAL_RATIO_LIMIT * max(self.packed, 1):
            raise _Restart(set(self.wide))
        return self.changed

    def entry(self, zf, entry, stored):
        info = _info(entry, stored)
        if not self.copy(zf, entry, info):
            return
        self.raw += info.file_size
        self.packed += info.compress_size
        if (not stored and info.file_size >= ENTRY_RATIO_MIN_BYTES
                and info.file_size > ENTRY_RATIO_LIMIT * max(info.compress_size, 1)):
            raise _Restart({entry.arcname})
        if not stored and info.file_size > TOTAL_RATIO_LIMIT * max(info.compress_size, 1):
            self.wide.append(entry.arcname)
        if self.raw >= ENTRY_RATIO_MIN_BYTES and self.raw > TOTAL_RATIO_LIMIT * max(self.packed, 1):
            raise _Restart(set(self.wide))

    def copy(self, zf, entry, info):
        try:
            fd = os.open(entry.path, _OPEN_FLAGS)
        except OSError:
            raise AddonError(UNREADABLE_TEXT.format(name=entry.arcname)) from None
        with os.fdopen(fd, 'rb') as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or (entry.st_ino and (before.st_dev, before.st_ino) != (
                    entry.st_dev, entry.st_ino)):
                self.changed += 1  # not the file that was walked: a link or another file in its place
                return False
            with zf.open(info, 'w') as dest:
                copied = self._chunks(source, dest, entry.size)
            after = os.fstat(source.fileno())
        if (copied != entry.size or after.st_size != entry.size or after.st_mtime_ns != entry.mtime_ns
                or not stat.S_ISREG(after.st_mode)):
            self.changed += 1
        return True

    def _chunks(self, source, dest, size):
        copied = 0
        while True:
            if self.cancel is not None and self.cancel.is_set():
                raise Cancelled()
            chunk = source.read(CHUNK_SIZE)
            if not chunk:
                return copied
            copied += len(chunk)
            if copied > size:
                return copied  # grew while zipping: counted as changed
            dest.write(chunk)
            self.done += len(chunk)
            if self.progress is not None and self.done - self.reported >= PROGRESS_EVERY:
                self.reported = self.done
                self.progress(self.done, self.total)


def _file_name(stem, now, token):
    moment = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    return f"{stem}-{moment:%Y%m%d-%H%M%S}-{token or secrets.token_hex(4)}.zip"


class _Owned:
    """Whether this run made the ``.part``: a ``.part`` that was already there is never deleted."""

    made = False


def _write_part(target, part, owned, walk, forced, cancel, progress, on_part):
    """Create the ``.part`` and write one pass into it; returns ``(sink, changed)``."""
    handle = os.fdopen(target.create_part(part), 'wb')
    owned.made = True
    try:
        if on_part is not None:
            on_part(target.part_path(part))
        sink = _HashingSink(handle)
        changed = _Pass(walk, sink, forced, cancel, progress).run()
    finally:
        handle.close()
    return sink, changed


def _self_check(target, part):
    """Read the written ``.part`` back with the worker's checks (E7's text on a refusal)."""
    with os.fdopen(target.open_read(part), 'rb') as handle:
        size = os.fstat(handle.fileno()).st_size
        try:
            precheck(handle, size)
            handle.seek(0)
            with zipfile.ZipFile(handle) as zf:
                scan(zf, DEFAULT_MAX_UNCOMPRESSED)
        except ZipRefused as exc:
            raise AddonError(REFUSED_TEXT.format(reason=exc)) from None
        except (zipfile.BadZipFile, OSError):
            raise AddonError(REFUSED_TEXT.format(reason="unreadable zip")) from None


def _passes(target, part, owned, walk, cancel, progress, on_part):
    """Write until a pass keeps the ratio rules (at most ``RESTARTS`` restarts); the finished sink."""
    forced = set()
    for restart in range(RESTARTS + 1):
        try:
            sink, changed = _write_part(target, part, owned, walk, forced, cancel, progress, on_part)
        except _Restart as again:
            target.unlink(part)
            owned.made = False
            if restart == RESTARTS or not again.names - forced:
                raise AddonError(RATIO_TEXT) from None
            forced = forced | again.names
            continue
        if changed:
            raise AddonError(CHANGED_TEXT.format(count=changed))
        return sink
    raise AssertionError("unreachable")


def write(walk, share_folder, upload_folder, stem, *, cancel=None, progress=None, on_part=None, now=None,
          token=None, use_fd=None):
    """Write the walked files as a zip on the share and publish it; returns ``Written``.

    ``upload_folder`` is share-relative.  ``on_part(path)`` gets the ``.part``'s path when it is created;
    ``progress(done, total)`` is called every 8 MiB of file bytes; ``cancel`` is an event.
    """
    problem = zip_names.component_problem(stem) if stem else "an empty name"
    if problem or '/' in stem or '\\' in stem:
        raise AddonError(STEM_TEXT.format(reason=problem or "it holds a slash"))
    upload = validate_share_relpath(upload_folder, kind='dir')
    name = _file_name(stem, now, token)
    archive_path = validate_share_relpath(f"{upload}/{name}", kind='file', suffix='.zip')
    part = f"{name}.part"
    target, owned = share_target.open_target(share_folder, upload, use_fd), _Owned()
    try:
        try:
            sink = _passes(target, part, owned, walk, cancel, progress, on_part)
            _self_check(target, part)
            if progress is not None:
                total = sum(entry.size for entry in walk.entries)
                progress(total, total)
            target.publish(part, name)
        except BaseException:
            if owned.made:
                try:
                    target.unlink(part)
                except OSError:
                    pass
            raise
    finally:
        target.close()
    return Written(archive_path, name, sink.digest.hexdigest(), sink.size)
