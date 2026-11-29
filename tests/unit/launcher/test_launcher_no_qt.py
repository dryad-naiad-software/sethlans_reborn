# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher imports no Qt and has no splash (AC-21, OQ-10).

A fresh interpreter (``-I``, so nothing this test process already imported
counts) imports the launcher entry and every module of the ``launcher``
package, which also covers the imports done lazily inside functions of the
launcher's own modules; then no PySide6, shiboken6, tray or splash module may
be loaded.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
PROBE = """
import importlib, pkgutil, sys
sys.path[:0] = sys.argv[1:]  # the repo root and manager/, as launcher.spec's pathex
import launcher.run_launcher
for info in pkgutil.iter_modules(sys.modules["launcher"].__path__):
    importlib.import_module("launcher." + info.name)
loaded = sorted(
    name for name in sys.modules
    if name.split(".")[0] in ("PySide6", "shiboken6")
    or name == "shared.run_tray" or name.startswith("shared.tray")
    or "splash" in name
)
print("LOADED:" + ",".join(loaded))
"""


def test_launcher_loads_no_qt_and_no_splash():
    """AC-21: no splash window on any start, and nothing reachable from run_launcher
    imports Qt or the tray (the tray is its own program)."""
    done = subprocess.run([sys.executable, "-I", "-c", PROBE, str(REPO_ROOT), str(REPO_ROOT / "manager")],
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == "LOADED:"
