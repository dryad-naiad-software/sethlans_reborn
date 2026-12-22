# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The installed HTTP stack bounds what a compressed streamed response costs in memory (issue #323).

Downloads count the bytes ``iter_content`` hands them, so a byte cap bounds
memory only if ``requests`` and ``urllib3`` decompress no further than the
chunk asked for. The response is a real ``requests.Response`` over a real
``urllib3.HTTPResponse`` with an in-memory body; no socket is opened.
"""
import io
import tracemalloc
import zlib

import requests
import urllib3

CHUNK = 8192
EXPANDED = 32 * 1024 * 1024
PEAK_LIMIT = 4 * 1024 * 1024


def _gzip(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


def test_first_chunk_of_a_nested_gzip_bomb_stays_within_the_memory_bound():
    """Issue #323: a ``gzip, gzip`` body is not expanded in full before the first chunk."""
    body = _gzip(_gzip(bytes(EXPANDED)))
    assert len(body) < 4096
    response = requests.Response()
    response.raw = urllib3.HTTPResponse(
        body=io.BytesIO(body), headers={"Content-Encoding": "gzip, gzip"}, status=200, preload_content=False)

    was_tracing = tracemalloc.is_tracing()
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        before = tracemalloc.get_traced_memory()[0]
        first = next(response.iter_content(chunk_size=CHUNK))
        peak = tracemalloc.get_traced_memory()[1] - before
    finally:
        if not was_tracing:
            tracemalloc.stop()
        response.close()

    assert first == bytes(len(first))
    assert 0 < len(first) <= CHUNK
    assert peak < PEAK_LIMIT
