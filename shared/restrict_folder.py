# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Owner-only permissions for a new identity folder (worker config store FR-26, worker management WM-ID-1).

The worker's identity folder holds ``config.json`` (token, machine id) and its
lock. Whoever creates it first (the worker, the manager writing the local
worker's config, a setup command) gets it owner-only: ``chmod 0700`` on POSIX,
``icacls /inheritance:r /grant:r <user>:F`` on Windows. Best effort: a failure
is logged, never raised. An existing folder is left as it is.
"""
import logging
import os
import platform
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


def ensure_restricted_dir(folder) -> None:
    """Create ``folder`` (and parents); restrict it to the owner when this call created it."""
    folder = Path(folder)
    newly_created = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    if not newly_created:
        return
    if platform.system() == "Windows":
        _apply_windows_acl(folder)
    else:
        try:
            os.chmod(folder, 0o700)
        except OSError as e:
            logger.error("Failed to chmod config parent %s: %s", folder, e)


def _apply_windows_acl(folder: Path) -> None:
    user = os.environ.get("USERNAME") or ""
    if not user:
        try:
            user = os.getlogin()
        except OSError:
            user = ""
    if not user:
        logger.error("Could not determine Windows user for icacls; skipping ACL on %s", folder)
        return
    try:
        subprocess.run(
            ["icacls", str(folder), "/inheritance:r", "/grant:r", f"{user}:F"],
            check=True, capture_output=True,
        )
    except (subprocess.SubprocessError, OSError) as e:
        logger.error("Failed to restrict config directory ACL on %s: %s", folder, e)
