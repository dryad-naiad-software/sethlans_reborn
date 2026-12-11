# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The source digest of the Sethlans Unreal plugin's C++ (UP-BLD-1).

SHA-256 over every file under ``Source/`` except the build's stamp file, plus the ``.uplugin`` without the keys the
build and the manager's assembly write (``Version``, ``VersionName``, ``EngineVersion``, ``Installed``) as
canonical JSON (sorted keys). Each file adds one line ``<path>\0<sha256 of its bytes>\n``, the lines sorted by
path, paths relative to the plugin folder and ``/``-separated. Python files are not in it: a Python change never
needs a new C++ build. Standard library only.
"""
import hashlib
import json
from pathlib import Path

UPLUGIN_NAME = "SethlansUnreal.uplugin"
STAMP_FILE = "Source/SethlansUnreal/Private/SethlansBuildStamp.inl"
VOLATILE_KEYS = ("Version", "VersionName", "EngineVersion", "Installed")
STAMP_TEXT = ("// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC\n//\n"
              "// SPDX-License-Identifier: GPL-2.0-or-later\n\n"
              '#define SETHLANS_BUILD_STAMP TEXT("{digest}")\n')


def stamp_text(digest: str) -> str:
    """The text of the build stamp file for ``digest`` (the build and the manager's assembly both write it)."""
    return STAMP_TEXT.format(digest=digest)


def canonical_uplugin(path) -> bytes:
    """The descriptor's bytes for the digest: volatile keys removed, keys sorted, no insignificant spaces."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in VOLATILE_KEYS:
        data.pop(key, None)
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _lines(plugin_dir: Path):
    entries = {UPLUGIN_NAME: hashlib.sha256(canonical_uplugin(plugin_dir / UPLUGIN_NAME)).hexdigest()}
    for path in (plugin_dir / "Source").rglob("*"):
        rel = path.relative_to(plugin_dir).as_posix()
        if path.is_file() and rel != STAMP_FILE:
            entries[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return [f"{rel}\0{entries[rel]}\n" for rel in sorted(entries)]


def source_digest(plugin_dir) -> str:
    """The 64-hex digest of the plugin folder ``plugin_dir`` (the one holding ``SethlansUnreal.uplugin``)."""
    h = hashlib.sha256()
    for line in _lines(Path(plugin_dir)):
        h.update(line.encode("utf-8"))
    return h.hexdigest()
