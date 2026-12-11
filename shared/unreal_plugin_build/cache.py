# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The cache of assembled Unreal plugin zips (UP-PKG-3).

One file per series, platform, version and final-zip hash under ``<manager data>/unreal-plugin/``, built once
under a per-``(series, platform)`` lock, written to a ``.part`` and moved with ``os.replace``. Each process assembles once per
series and platform; size and SHA-256 are kept in memory. Standard library plus ``shared/``, no Django.
"""
import hashlib
import logging
import os
import threading
from pathlib import Path
from typing import Dict, NamedTuple, Optional, Tuple

from shared.frozen_paths import get_data_dir
from shared.unreal_plugin_build import readiness
from shared.unreal_plugin_build.assemble import build_plugin_zip

logger = logging.getLogger(__name__)


class Cached(NamedTuple):
    path: Path
    size: int
    sha256: str


_registry_lock = threading.Lock()
_key_locks: Dict[Tuple[str, str], threading.Lock] = {}
_known: Dict[tuple, Cached] = {}


def reset():
    """Forget the in-memory facts and locks (for tests; files stay)."""
    with _registry_lock:
        _key_locks.clear()
        _known.clear()


def cache_dir() -> Path:
    return get_data_dir("manager") / "unreal-plugin"


def _lock_for(key) -> threading.Lock:
    with _registry_lock:
        return _key_locks.setdefault(key, threading.Lock())


def _remove_stale(folder: Path, series: str, platform: str, current: str) -> None:
    for pattern in (f"SethlansUnreal-*-UE{series}-{platform}-*.zip", f"SethlansUnreal-*-UE{series}-{platform}-*.part"):
        for path in folder.glob(pattern):
            if path.name == current:
                continue
            try:
                path.unlink()
            except OSError as exc:
                logger.warning("Could not remove the stale Unreal plugin file %s: %s", path, exc)


def _build(series: str, platform: str, version: str, ready) -> Cached:
    """Assemble once; the file name carries the first 16 hex digits of the final zip's SHA-256."""
    data = build_plugin_zip(series, platform, version, ready)
    sha = hashlib.sha256(data).hexdigest()
    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"SethlansUnreal-{version}-UE{series}-{platform}-{sha[:16]}.zip"
    if not path.exists():
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        os.replace(part, path)
        logger.info("Unreal plugin zip %s built (%d bytes)", path.name, len(data))
    _remove_stale(folder, series, platform, path.name)
    return Cached(path, len(data), sha)


def lookup(series: str, platform: str, version: str):
    """``(Cached or None, Readiness)``: the zip, assembled once per process, and the readiness it came from.

    ``None`` when the series and platform are not ready. A failed assembly raises (nothing is kept).
    """
    ready = readiness.check(series, platform)
    if not ready.ready:
        return None, ready
    key = (series, platform, version, ready.info["source_digest"])
    with _lock_for((series, platform)):
        cached = _known.get(key)
        if cached is None or not cached.path.is_file():
            cached = _known[key] = _build(series, platform, version, ready)
        return cached, ready


def get(series: str, platform: str, version: str) -> Optional[Cached]:
    """The cached zip, or ``None`` when not ready (see :func:`lookup`)."""
    return lookup(series, platform, version)[0]
