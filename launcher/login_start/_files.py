# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic file writes for the macOS and Linux login entries (FR-AL-4)."""
from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path
from typing import Optional


def read_bytes(path: Path) -> Optional[bytes]:
    """The file's bytes, or ``None`` when it does not exist."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def write_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a temp file in the same folder and ``os.replace``
    (the temp file is created owner-only, so the entry is mode 0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def remove_file(path: Path) -> bool:
    """Delete ``path``; ``True`` when it existed."""
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True
