# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Whether this Python has zstd (the standard library's ``compression.zstd``
and its ``_zstd`` extension), for the tests that read the zstd scene
fixtures (``s50.blend``, ``s50v.zip``, ``s50.blend`` in ``s50z.zip``).

A CPython built without libzstd has no ``_zstd``; those tests are then
skipped with a reason instead of failing (#432).
"""
import pytest

try:
    import compression.zstd  # noqa: F401
except ImportError:
    HAS_ZSTD = False
else:
    HAS_ZSTD = True

needs_zstd = pytest.mark.skipif(not HAS_ZSTD, reason='this Python has no zstd support (_zstd missing) (#432)')
