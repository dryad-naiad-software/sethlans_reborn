# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Manifests of two build outputs, for the log when the two builds' zips differ (UP-BLD-3, UP-BLD-5)."""
import hashlib
from pathlib import Path

HOST_PROJECT = "HostProject/"


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(out) -> dict:
    """``{relative path: {"size", "sha256"}}`` of every file under ``out`` except ``HostProject/``."""
    out = Path(out)
    files = {}
    for path in sorted(p for p in out.rglob("*") if p.is_file()):
        rel = path.relative_to(out).as_posix()
        if not rel.startswith(HOST_PROJECT):
            files[rel] = {"size": path.stat().st_size, "sha256": sha256_file(path)}
    return files


def shipped_manifest(out, platform, debug_suffixes, uplugin="SethlansUnreal.uplugin") -> dict:
    """The part of a build output that is shipped: ``Binaries/<platform>/`` without debug files, and the descriptor."""
    suffixes = tuple(s.casefold() for s in debug_suffixes)
    return {rel: entry for rel, entry in manifest(out).items()
            if (rel.startswith(f"Binaries/{platform}/") and not rel.casefold().endswith(suffixes)) or rel == uplugin}


def diff(first, second) -> dict:
    """What differs between two manifests: files in one only, and files whose content differs."""
    return {"only_in_first": sorted(set(first) - set(second)),
            "only_in_second": sorted(set(second) - set(first)),
            "differ": sorted(rel for rel in set(first) & set(second) if first[rel]["sha256"] != second[rel]["sha256"])}
