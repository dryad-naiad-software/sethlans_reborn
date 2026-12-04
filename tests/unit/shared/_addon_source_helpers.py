# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Helpers for the add-on build tests: copy the real add-on source, make folder links.

Junctions need no link rights on Windows (``_winapi``); a symlink skips the
test where the account cannot make one.
"""

import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "blender_addon" / "sethlans"

try:
    import _winapi
except ImportError:  # not Windows
    _winapi = None


def copy_addon(dest: Path) -> Path:
    """Copy the real add-on source (no caches) to ``dest`` and return it."""
    shutil.copytree(ADDON, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def link_dir(kind: str, link: Path, target: Path) -> None:
    """Make ``link`` a junction or folder symlink to ``target``, or skip the test."""
    if kind == "junction":
        if _winapi is None:
            pytest.skip("junctions exist only on Windows")
        _winapi.CreateJunction(str(target), str(link))
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot make a symlink here: {exc}")


def case_sensitive_dir(folder: Path) -> bool:
    """Whether ``folder`` holds ``a`` and ``A`` as two files."""
    (folder / "case_probe").write_text("a")
    (folder / "CASE_PROBE").write_text("b")
    found = sorted(p.name for p in folder.iterdir() if p.name.lower() == "case_probe")
    for name in found:
        (folder / name).unlink()
    return len(found) == 2
