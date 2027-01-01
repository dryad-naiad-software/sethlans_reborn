# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux worker bundle leaves the C++ runtime to the computer (UL-CARD-2)."""
from __future__ import annotations

import sys

from .conftest import ALL_SPECS, SPEC_DIR


def test_the_cpp_runtime_is_left_out_and_nothing_else(monkeypatch):
    """UL-CARD-2: a driver built with a newer compiler must load inside the packaged worker."""
    monkeypatch.syspath_prepend(str(SPEC_DIR))
    monkeypatch.delitem(sys.modules, "driver_libs", raising=False)
    from driver_libs import without_driver_libraries
    kept = [("libz.so.1", "/lib/libz.so.1", "BINARY"), ("libexpat.so.1", "/lib/libexpat.so.1", "BINARY"),
            ("python3.14/lib-dynload/_ctypes.so", "/x/_ctypes.so", "EXTENSION")]
    left_out = [("libstdc++.so.6", "/lib/libstdc++.so.6", "BINARY"), ("psutil/libgcc_s.so.1", "/lib/libgcc_s.so.1", "BINARY")]
    assert without_driver_libraries(left_out + kept) == kept


def test_the_worker_spec_uses_it_on_linux():
    """UL-CARD-2: PyInstaller's analysis cannot run in a unit test, so the text is checked."""
    text = ALL_SPECS["worker"].read_text(encoding="utf-8")
    before_pyz = text.split("\npyz = PYZ(")[0]
    assert "if sys.platform == 'linux':\n    a.binaries = without_driver_libraries(a.binaries)\n" in before_pyz
