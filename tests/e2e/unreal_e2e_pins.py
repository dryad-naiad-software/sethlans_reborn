# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The pins (SHA-256) of the project's archive and overlay for the real Unreal E2E.

On Windows they come from ``manage.py unreal_fingerprint``, the way an admin
gets them (FR-MS-4). That command opens the UNC path of the share, which no
other system can do, so elsewhere the same digests are made here from the
folder that stands for the share.
"""

import hashlib
import subprocess
import sys

from shared.unreal.overlay_digest import compute_overlay_digest
from tests.e2e import unreal_e2e_system
from tests.e2e.process_manager import MANAGE_PY

_FINGERPRINT_TIMEOUT = 900


def fingerprint(manager_env, share, relpath):
    """The pin of ``relpath`` on the share: a file's SHA-256 or an overlay folder's digest."""
    if unreal_e2e_system.is_windows():
        return _from_the_command(manager_env, relpath)
    path = unreal_e2e_system.share_file(share, relpath)
    if path.is_dir():
        return compute_overlay_digest(path).digest
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _from_the_command(manager_env, relpath):
    result = subprocess.run(
        [sys.executable, MANAGE_PY, "unreal_fingerprint", relpath],
        env=manager_env, capture_output=True, text=True,
        timeout=_FINGERPRINT_TIMEOUT,
    )
    assert result.returncode == 0, (
        f"unreal_fingerprint {relpath} failed: {result.stderr[-2000:]}"
    )
    for line in result.stdout.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.endswith("_sha256"):
            return value.strip()
    raise AssertionError(f"No pin in unreal_fingerprint output: {result.stdout!r}")
