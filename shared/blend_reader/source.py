# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The decompressed bytes of a ``.blend`` (Blender scenes SC-RD-3, SC-RD-4).

The compression comes from the first bytes: gzip (``1f 8b``) through
``gzip``; zstd (``28 b5 2f fd``) through the standard library's
``compression.zstd.ZstdFile`` with ``window_log_max`` 24 (a 16 MiB window,
set explicitly); anything else is read as plain and checked by the header
parser. No third-party package is used.

``Source`` counts the decompressed bytes against a cap, checks the
deadline on every 1 MiB read or skipped, and turns every decompression or
I/O failure into ``BlendReadError`` (naming the error's class only, so no
local path reaches the user). A body that is not kept is skipped with
``seek`` only on a plain regular file of known size; otherwise it is read
and discarded, so zip CRC checks still run.
"""
import gzip
import io
import os
import zipfile
import zlib
from compression import zstd

from shared.blend_reader.errors import BlendReadError
from shared.blend_reader.limits import NO_DEADLINE, Deadline

GZIP_MAGIC = b'\x1f\x8b'
ZSTD_MAGIC = b'\x28\xb5\x2f\xfd'
ZSTD_WINDOW_LOG_MAX = 24
CHUNK = 1024 * 1024
_READ_ERRORS = (OSError, EOFError, ValueError, zlib.error, zipfile.BadZipFile, zstd.ZstdError)


def damaged(exc: BaseException) -> BlendReadError:
    """A read error naming only the class of ``exc`` (its text may hold a local path)."""
    return BlendReadError(f"damaged .blend data ({type(exc).__name__})")


class Prefixed(io.RawIOBase):
    """``head`` followed by the rest of ``stream`` (a peek without seeking)."""

    def __init__(self, head: bytes, stream):
        super().__init__()
        self._head = head
        self._stream = stream

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        if self._head:
            count = min(len(buffer), len(self._head))
            buffer[:count] = self._head[:count]
            self._head = self._head[count:]
            return count
        data = self._stream.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


class Source:
    """Decompressed ``.blend`` bytes, at most ``cap`` of them."""

    def __init__(self, stream, cap: int, size: int | None = None, deadline: Deadline = NO_DEADLINE):
        self._stream = stream
        self._cap = cap
        self._size = size  # set only for a plain, seekable regular file
        self._deadline = deadline
        self.pos = 0
        self.compression = 'plain'

    def _count(self, amount: int) -> None:
        self.pos += amount
        if self.pos > self._cap:
            raise BlendReadError(f"the .blend is larger than {self._cap} bytes when decompressed")

    def read(self, size: int) -> bytes:
        """Up to ``size`` bytes; fewer only at the end of the input."""
        parts, wanted = [], size
        try:
            while wanted > 0:
                self._deadline.check()
                data = self._stream.read(min(wanted, CHUNK))
                if not data:
                    break
                self._count(len(data))
                parts.append(data)
                wanted -= len(data)
        except _READ_ERRORS as exc:
            raise damaged(exc) from exc
        return b''.join(parts)

    def skip(self, size: int) -> int:
        """Skip ``size`` bytes; returns how many were there."""
        if self._size is None:
            skipped = 0
            while skipped < size:
                data = self.read(min(size - skipped, CHUNK))
                if not data:
                    break
                skipped += len(data)
            return skipped
        available = max(self._size - self.pos, 0)
        amount = min(size, available)
        try:
            self._stream.seek(amount, os.SEEK_CUR)
        except _READ_ERRORS as exc:
            raise damaged(exc) from exc
        self._count(amount)
        return amount


def open_source(raw, cap: int, plain_size: int | None = None, deadline: Deadline = NO_DEADLINE) -> Source:
    """A ``Source`` over ``raw``, decompressing by its magic.

    ``plain_size`` is the size of ``raw`` when it is a seekable regular
    file; ``raw`` is then rewound instead of wrapped.
    """
    try:
        head = raw.read(4)
        if plain_size is not None:
            raw.seek(0)
            stream = raw
        else:
            stream = io.BufferedReader(Prefixed(head, raw))
        if head.startswith(GZIP_MAGIC):
            source = Source(gzip.GzipFile(fileobj=stream, mode='rb'), cap, deadline=deadline)
            source.compression = 'gzip'
        elif head == ZSTD_MAGIC:
            options = {zstd.DecompressionParameter.window_log_max: ZSTD_WINDOW_LOG_MAX}
            source = Source(zstd.ZstdFile(stream, mode='rb', options=options), cap, deadline=deadline)
            source.compression = 'zstd'
        else:
            source = Source(stream, cap, size=plain_size, deadline=deadline)
    except _READ_ERRORS as exc:
        raise damaged(exc) from exc
    return source
