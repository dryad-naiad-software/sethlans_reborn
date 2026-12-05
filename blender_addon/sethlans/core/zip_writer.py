# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Writing the project folder's zip so the manager accepts it (BA-ZIP-3).

- Files already compressed (``.png``, ``.jpg``, ``.jpeg``, ``.exr``,
  ``.zip``, ``.mp4``, ``.mov``, ``.vdb``, ``.abc``, and the packed copy) are
  ``STORED``; every other file is ``DEFLATED``.
- Each entry is a regular file (mode ``0644``, Unix), with a fixed date, no
  directory entries, no links and no encryption.
- The manager refuses an entry of 1 MiB or more that deflates more than
  200 times, and a zip whose total ratio is above 100 (a black frame
  sequence can do both).  After writing, any such entry is chosen to be
  stored instead, then the largest savings until the total is within the
  limit, and the zip is written once more.
- Each file is opened without following a link (``O_NOFOLLOW`` where the
  system has it) and must still be a regular file with the identity
  (``st_dev``, ``st_ino``) it had when it was chosen; a file that cannot
  be opened, or was replaced or changed size, stops the send with its name
  in the zip.
- Files are copied in 1 MiB chunks; the cancel event is checked and
  ``progress(done, total)`` called between chunks.
"""

import os
import stat
import zipfile

from .errors import AddonError, Cancelled

STORED_EXTENSIONS = frozenset({'.png', '.jpg', '.jpeg', '.exr', '.zip', '.mp4', '.mov', '.vdb', '.abc'})
CHUNK_SIZE = 1024 * 1024
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
UNIX = 3
FILE_MODE = (stat.S_IFREG | 0o644) << 16
ENTRY_RATIO_LIMIT = 200
ENTRY_RATIO_MIN_BYTES = 1024 * 1024
TOTAL_RATIO_LIMIT = 100
CHANGED_TEXT = "A file changed while it was zipped: {name}. Send again."
UNREADABLE_TEXT = "A file could not be read for the zip: {name}."
OPEN_FLAGS = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
RATIO_TEXT = "The zip of the project folder could not be made within the manager's compression limits."
WRITES = 2


def is_stored(arcname):
    """``True`` when the file is stored as it is (already compressed)."""
    return os.path.splitext(arcname)[1].lower() in STORED_EXTENSIONS


def _entry_info(arcname, size, stored):
    info = zipfile.ZipInfo(arcname, FIXED_TIME)
    info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    info.create_system = UNIX
    info.external_attr = FILE_MODE
    info.file_size = size  # lets zipfile choose Zip64 for a large file before it is written
    return info


def _open(source, arcname, identity):
    """The file opened for reading, checked to be the regular file that was chosen (``identity``, when known)."""
    try:
        fd = os.open(source, OPEN_FLAGS)
    except OSError:
        raise AddonError(UNREADABLE_TEXT.format(name=arcname)) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (identity and (info.st_dev, info.st_ino) != tuple(identity)):
            raise AddonError(CHANGED_TEXT.format(name=arcname))
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


class _Copy:
    """Copies the files into one zip, counting bytes for ``progress``."""

    def __init__(self, total, cancel_event, progress):
        self.total, self.cancel_event, self.progress = total, cancel_event, progress
        self.done = 0

    def file(self, zf, source, arcname, size, stored, identity):
        copied = 0
        with _open(source, arcname, identity) as src, zf.open(_entry_info(arcname, size, stored), 'w') as dest:
            while True:
                if self.cancel_event is not None and self.cancel_event.is_set():
                    raise Cancelled()
                chunk = src.read(CHUNK_SIZE)
                if not chunk:
                    break
                copied += len(chunk)
                if copied > size:
                    break
                dest.write(chunk)
                self.done += len(chunk)
                if self.progress is not None:
                    self.progress(self.done, self.total)
        if copied != size:
            raise AddonError(CHANGED_TEXT.format(name=arcname))


def _write_once(items, out_path, forced, cancel_event, progress):
    copy = _Copy(sum(item[2] for item in items), cancel_event, progress)
    with zipfile.ZipFile(out_path, 'w', allowZip64=True) as zf:
        for source, arcname, size, stored, identity in items:
            copy.file(zf, source, arcname, size, stored or arcname in forced, identity)
        return zf.infolist()


def _over_entry_limit(info):
    return info.file_size >= ENTRY_RATIO_MIN_BYTES and info.file_size / max(info.compress_size, 1) > ENTRY_RATIO_LIMIT


def ratio_fixes(infos):
    """The names to store instead of deflate so the zip passes the manager's ratio rules (empty: it passes)."""
    deflated = [info for info in infos if info.compress_type == zipfile.ZIP_DEFLATED]
    fixes = {info.filename for info in deflated if _over_entry_limit(info)}
    total = sum(info.file_size for info in infos)
    compressed = sum(info.file_size if info.filename in fixes else info.compress_size for info in infos)
    rest = sorted((info for info in deflated if info.filename not in fixes),
                  key=lambda info: info.file_size - info.compress_size, reverse=True)
    for info in rest:
        if total <= TOTAL_RATIO_LIMIT * max(compressed, 1):
            break
        fixes.add(info.filename)
        compressed += info.file_size - info.compress_size
    return fixes


def write(items, out_path, cancel_event=None, progress=None):
    """Write ``items`` (``(source, arcname, size, stored, identity)``) to the zip ``out_path``; its size in bytes.

    ``identity`` is ``(st_dev, st_ino)`` from when the file was chosen, or ``()`` not to check it.
    """
    forced = set()
    for _attempt in range(WRITES):
        fixes = ratio_fixes(_write_once(items, out_path, forced, cancel_event, progress))
        if not fixes - forced:
            return os.path.getsize(out_path)
        forced |= fixes
    raise AddonError(RATIO_TEXT)
