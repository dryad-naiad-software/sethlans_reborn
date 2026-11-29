# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``<settings>/setup/answers_used``: the answers files already applied (FR-UA-6).

After a successful unattended setup the file's path (resolved with
``os.path.realpath``, so a Windows short name and the long one are the
same file), the SHA-256 of the bytes read and the time (ISO 8601 UTC) are
added. A file whose path and SHA-256 are both listed is not applied again
(owner decision 2026-11-29 b: skipped, exit 0); an edited file has a new
SHA-256 and is applied. Paths compare as the OS does (``normcase``).

The list is JSON, ``{"version": 1, "used": [{"path", "sha256", "used_at"}]}``,
written whole, owner-only and atomically (``settings_file_io.atomic_replace``)
and read only when this user owns it (``read_owned_file``). It keeps the
last :data:`MAX_ENTRIES` entries. A list that exists but cannot be read
or parsed raises :class:`UsedListError`: whether a file was used cannot
be told, so nothing is applied.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
from typing import List, Optional

from shared.settings_file import SETUP_SUBDIR, get_settings_dir
from shared.settings_file_io import atomic_replace, ensure_owner_only_dir, read_owned_file

USED_NAME = "answers_used"
FORMAT_VERSION = 1
MAX_BYTES = 256 * 1024
MAX_ENTRIES = 200


class UsedListError(OSError):
    """``answers_used`` exists but cannot be read or is not a list this module wrote."""


def used_path(settings_dir: Optional[Path] = None) -> Path:
    return (settings_dir or get_settings_dir()) / SETUP_SUBDIR / USED_NAME


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolved(path) -> str:
    """The path recorded and compared: absolute, links and short names resolved."""
    return os.path.realpath(os.path.abspath(os.fspath(path)))


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(left) == os.path.normcase(right)


def _entries(path: Path) -> List[dict]:
    try:
        data = read_owned_file(path, MAX_BYTES)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise UsedListError(f"The list of used answers files {path} cannot be read ({exc}).") from None
    try:
        if len(data) > MAX_BYTES:
            raise ValueError("too large")
        content = json.loads(data.decode("utf-8"))
        entries = content["used"]
        if content.get("version") != FORMAT_VERSION or not isinstance(entries, list):
            raise ValueError("unknown format")
        return [entry for entry in entries
                if isinstance(entry, dict) and isinstance(entry.get("path"), str)
                and isinstance(entry.get("sha256"), str)]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UsedListError(f"The list of used answers files {path} is not readable; "
                            f"delete it to apply answers files again.") from None


def find(answers_path, sha256: str, settings_dir: Optional[Path] = None) -> Optional[dict]:
    """The entry of ``answers_path`` with ``sha256``, or ``None``; raises :class:`UsedListError`."""
    for entry in _entries(used_path(settings_dir)):
        if entry["sha256"] == sha256 and _same_path(entry["path"], resolved(answers_path)):
            return entry
    return None


def record(answers_path, sha256: str, settings_dir: Optional[Path] = None) -> Path:
    """Add ``answers_path`` and ``sha256`` with the time now; raises ``OSError``."""
    path = used_path(settings_dir)
    ensure_owner_only_dir(path.parent.parent)
    ensure_owner_only_dir(path.parent)
    entries = _entries(path)
    entries.append({
        "path": resolved(answers_path),
        "sha256": sha256,
        "used_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    })
    content = {"version": FORMAT_VERSION, "used": entries[-MAX_ENTRIES:]}
    atomic_replace(path, (json.dumps(content, indent=1) + "\n").encode("utf-8"))
    return path
