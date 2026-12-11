# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's zip checks, mirrored (UP-ZIP-3 self-check, UP-ZIP-5).

Mirrors ``shared/archive_rules/zip_precheck.precheck`` and
``shared/archive_rules/zip_scan.scan``: the same limits and the same
refusals, in the same order, so a zip that passes here passes the worker's
pre-check and pre-scan.  A refusal is a ``ZipRefused`` (a ``ValueError``)
with the reason and the entry name; the texts may differ from the worker's.
A unit test runs the same cases through both.  Standard library and the
shared ``zip_names`` only.

``precheck(handle)`` reads the records of an open binary file with
``seek`` and ``read`` before any ``zipfile.ZipFile`` is made, so a hostile
header cannot make ``ZipFile`` allocate millions of ``ZipInfo`` objects.
``scan(zf, max_uncompressed)`` checks every entry of an opened
``ZipFile`` against the raw ``orig_filename``.
"""

import stat
import struct
import zipfile
from dataclasses import dataclass

from . import zip_names

MAX_ENTRIES = 200_000
MAX_CD_BYTES = 64 * 1024 * 1024
ENTRY_RATIO_LIMIT = 200
ENTRY_RATIO_MIN_BYTES = 1024 * 1024
TOTAL_RATIO_LIMIT = 100
ALLOWED_METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
DEFAULT_MAX_UNCOMPRESSED = 256 * 1024 ** 3  # the worker's default (MAX_ARCHIVE_UNCOMPRESSED_GB)
REFUSED_TEXT = "The zip cannot be used by the farm: {reason}."

_EOCD = struct.Struct('<4s4H2LH')
_EOCD_SIG = b'PK\x05\x06'
_LOC64 = struct.Struct('<4sLQL')
_LOC64_SIG = b'PK\x06\x07'
_EOCD64 = struct.Struct('<4sQ2H2L4Q')
_EOCD64_SIG = b'PK\x06\x06'
_CDH = struct.Struct('<4s4B4HL2L5H2L')
_CDH_SIG = b'PK\x01\x02'
_MAX_COMMENT = 0xFFFF
_UNIX = 3


class ZipRefused(ValueError):
    """A zip, or one entry of it, breaks a farm rule; ``reason`` and ``entry`` say which."""

    def __init__(self, reason, entry=''):
        self.reason = reason
        self.entry = entry
        super().__init__(f"{reason} (entry {entry[:200]!r})" if entry else reason)


@dataclass(frozen=True)
class PrecheckResult:
    entries: int
    cd_size: int
    cd_offset: int
    zip64: bool


@dataclass(frozen=True)
class ScannedEntry:
    info: zipfile.ZipInfo
    relpath: str
    is_dir: bool


@dataclass(frozen=True)
class ScanResult:
    entries: tuple
    total_uncompressed: int
    total_compressed: int

    @property
    def file_relpaths(self):
        return tuple(entry.relpath for entry in self.entries if not entry.is_dir)


def _find_eocd(handle, size):
    if size < _EOCD.size:
        raise ZipRefused("file is too small to be a zip archive")
    handle.seek(size - _EOCD.size)
    data = handle.read(_EOCD.size)
    if data[:4] == _EOCD_SIG and data[-2:] == b'\x00\x00':
        return size - _EOCD.size, _EOCD.unpack(data)
    tail_len = min(size, _EOCD.size + _MAX_COMMENT)
    handle.seek(size - tail_len)
    tail = handle.read(tail_len)
    start = tail.rfind(_EOCD_SIG)
    if start < 0 or start + _EOCD.size > len(tail):
        raise ZipRefused("no End Of Central Directory record")
    return size - tail_len + start, _EOCD.unpack(tail[start:start + _EOCD.size])


def _read_record64(handle, pos):
    handle.seek(pos)
    data = handle.read(_EOCD64.size)
    if len(data) != _EOCD64.size:
        raise ZipRefused("truncated Zip64 End Of Central Directory record")
    return data


def _read_zip64(handle, eocd_pos):
    """``(location, entries, cd_size, cd_offset)`` from the Zip64 record, or None (as ``zipfile._EndRecData64``)."""
    offset = eocd_pos - _LOC64.size
    if offset < 0:
        return None
    handle.seek(offset)
    loc = _LOC64.unpack(handle.read(_LOC64.size))
    if loc[0] != _LOC64_SIG:
        return None
    _sig, disk_no, reloff, disks = loc
    if disk_no != 0 or disks > 1:
        raise ZipRefused("multi-disk Zip64 archives are not supported")
    offset -= _EOCD64.size
    if offset < 0 or reloff > offset:
        raise ZipRefused("inconsistent Zip64 End Of Central Directory locator")
    extra = offset - reloff
    data = _read_record64(handle, reloff)
    if data[:4] != _EOCD64_SIG and reloff != offset:
        extra, data = 0, _read_record64(handle, offset)
    if data[:4] != _EOCD64_SIG:
        raise ZipRefused("Zip64 locator without its record")
    rec = _EOCD64.unpack(data)
    if rec[9] + rec[8] != reloff or rec[1] + 12 != _EOCD64.size + extra:
        raise ZipRefused("inconsistent Zip64 End Of Central Directory record")
    if rec[4] != 0 or rec[5] != 0 or rec[6] != rec[7]:
        raise ZipRefused("multi-disk Zip64 archives are not supported")
    return offset - extra, rec[7], rec[8], rec[9]


def _check_declared(entries, cd_size, cd_offset, location):
    if entries > MAX_ENTRIES:
        raise ZipRefused(f"declares {entries} entries (limit {MAX_ENTRIES})")
    if cd_size > MAX_CD_BYTES:
        raise ZipRefused(f"declares a {cd_size}-byte central directory (limit {MAX_CD_BYTES})")
    concat = location - cd_size - cd_offset  # bytes in front of the archive, as zipfile computes
    if concat < 0:
        raise ZipRefused("inconsistent End Of Central Directory (directory beyond the record)")
    return cd_offset + concat


def _walk_headers(handle, start, cd_size):
    """Count the central-directory headers without building ``ZipInfo`` objects."""
    handle.seek(start)
    consumed = count = 0
    while consumed < cd_size:
        header = handle.read(_CDH.size)
        if len(header) != _CDH.size or header[:4] != _CDH_SIG:
            raise ZipRefused("corrupt central directory header")
        fields = _CDH.unpack(header)
        variable = fields[12] + fields[13] + fields[14]  # name, extra, comment lengths
        if len(handle.read(variable)) != variable:
            raise ZipRefused("truncated central directory")
        consumed += _CDH.size + variable
        count += 1
        if count > MAX_ENTRIES:
            raise ZipRefused(f"central directory has more than {MAX_ENTRIES} entries")
    if consumed != cd_size:
        raise ZipRefused("central directory size does not match its headers")
    return count


def precheck(handle, size):
    """Validate the End Of Central Directory records of the open binary file ``handle`` of ``size`` bytes."""
    eocd_pos, eocd = _find_eocd(handle, size)
    _sig, disk_no, disk_cd, entries_disk, entries, cd_size, cd_offset, _comment = eocd
    if disk_no != 0 or disk_cd != 0 or entries_disk != entries:
        raise ZipRefused("multi-disk archives are not supported")
    location, zip64 = eocd_pos, False
    z64 = _read_zip64(handle, eocd_pos)
    if z64 is not None:
        location, entries, cd_size, cd_offset = z64
        zip64 = True
    start = _check_declared(entries, cd_size, cd_offset, location)
    count = _walk_headers(handle, start, cd_size)
    if count != entries:
        raise ZipRefused(f"central directory has {count} entries but declares {entries}")
    return PrecheckResult(entries=entries, cd_size=cd_size, cd_offset=start, zip64=zip64)


def _raw_name(info):
    return getattr(info, 'orig_filename', None) or info.filename


def _relpath(name, is_dir):
    """The name's rules (the worker's ``normalize_relpath``): the ``/``-separated path, or a ``ZipRefused``."""
    text = name.replace('\\', '/')
    if is_dir and text.endswith('/'):
        text = text[:-1]
    problem = zip_names.name_problem(text)
    if problem:
        raise ZipRefused(problem, name)
    return text


def _check_mode(info, name):
    kind = stat.S_IFMT(info.external_attr >> 16)
    if kind == stat.S_IFLNK:
        raise ZipRefused("symlink entry", name)
    if info.create_system == _UNIX and kind not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise ZipRefused("special file entry", name)


def _check_entry(info):
    name = _raw_name(info)
    is_dir = name.replace('\\', '/').endswith('/')
    relpath = _relpath(name, is_dir)
    _check_mode(info, name)
    if info.flag_bits & 0x1:
        raise ZipRefused("encrypted entry", name)
    if info.compress_type not in ALLOWED_METHODS:
        raise ZipRefused(f"compression method {info.compress_type} is not STORED or DEFLATED", name)
    if is_dir and info.file_size:
        raise ZipRefused("directory entry with data", name)
    if (info.file_size >= ENTRY_RATIO_MIN_BYTES
            and info.file_size / max(info.compress_size, 1) > ENTRY_RATIO_LIMIT):
        raise ZipRefused(f"compression ratio above {ENTRY_RATIO_LIMIT}", name)
    return ScannedEntry(info=info, relpath=relpath, is_dir=is_dir)


def _check_names(entries):
    seen = {}
    for entry in entries:
        key = zip_names.fold_key(entry.relpath)
        if key in seen:
            raise ZipRefused("duplicate name (case-insensitive)", entry.relpath)
        seen[key] = entry
    prefixes = set()
    for key in seen:
        prefixes.update(key[:depth] for depth in range(1, len(key)))
    for key, entry in seen.items():
        if not entry.is_dir and key in prefixes:
            raise ZipRefused("name is both a file and a directory", entry.relpath)


def scan(zf, max_uncompressed=DEFAULT_MAX_UNCOMPRESSED):
    """Pre-scan every entry of the ``ZipFile`` ``zf``; raises ``ZipRefused``."""
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise ZipRefused(f"more than {MAX_ENTRIES} entries")
    entries = [_check_entry(info) for info in infos]
    _check_names(entries)
    total = sum(entry.info.file_size for entry in entries)
    compressed = sum(entry.info.compress_size for entry in entries)
    if total > max_uncompressed:
        raise ZipRefused(f"declared uncompressed size {total} exceeds the limit {max_uncompressed}")
    if total / max(compressed, 1) > TOTAL_RATIO_LIMIT:
        raise ZipRefused(f"total compression ratio above {TOTAL_RATIO_LIMIT}")
    return ScanResult(entries=tuple(entries), total_uncompressed=total, total_compressed=compressed)
