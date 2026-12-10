# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``build-info.json`` and the build zip (UP-BLD-3 steps 5 and 6)."""
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from shared import deterministic_zip
from shared.unreal_plugin_digest import UPLUGIN_NAME
from tools.unreal_plugin_builder.compare import sha256_file
from tools.unreal_plugin_builder.errors import BuildRefused

PLUGIN = "SethlansUnreal"
INFO_NAME = "build-info.json"
COMMIT_RE = re.compile(r"^[0-9a-f]{40}\Z")


def git_commit(repo_root, environ, run=subprocess.run) -> str:
    """``GITHUB_SHA`` when it is 40 hex digits, else ``git rev-parse HEAD``; neither is ``BuildRefused``."""
    sha = environ.get("GITHUB_SHA", "")
    if COMMIT_RE.match(sha):
        return sha
    try:
        done = run(["git", "rev-parse", "HEAD"], cwd=str(repo_root), capture_output=True, text=True, timeout=30)
        sha = (done.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        sha = ""
    if not COMMIT_RE.match(sha):
        raise BuildRefused("cannot tell the git commit: no valid GITHUB_SHA and `git rev-parse HEAD` failed")
    return sha


def shipped_files(out, platform, debug_suffixes) -> dict:
    """``{zip path: file}`` for every file under ``Binaries/<platform>/`` that is not a debug file."""
    out = Path(out)
    suffixes = tuple(s.casefold() for s in debug_suffixes)
    found = {}
    for path in sorted((out / "Binaries" / platform).rglob("*")):
        if path.is_file() and not path.name.casefold().endswith(suffixes):
            found[path.relative_to(out).as_posix()] = path
    return found


def build_info(series, engine_build, platform, digest, commit, pin, files, now=None) -> dict:
    when = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema": 1, "plugin": PLUGIN, "engine_series": series, "engine_build": engine_build,
            "platform": platform, "source_digest": digest, "git_commit": commit, "toolchain": dict(pin.toolchain),
            "built_at": when, "files": {rel: sha256_file(path) for rel, path in files.items()}}


def info_bytes(info) -> bytes:
    return (json.dumps(info, sort_keys=True, indent=1) + "\n").encode("utf-8")


def build_zip(out, info_data: bytes, files) -> bytes:
    """The build zip: the output's own ``.uplugin``, ``build-info.json`` and ``files``; nothing else."""
    members = {UPLUGIN_NAME: (Path(out) / UPLUGIN_NAME).read_bytes(), INFO_NAME: info_data}
    members.update({rel: path.read_bytes() for rel, path in files.items()})
    return deterministic_zip.zip_bytes(members)


def zip_name(series, platform, digest) -> str:
    return f"unreal-plugin-ue{series}-{platform}-{digest[:16]}.zip"
