# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""File-based IPC from the tray to the launcher.

The tray writes one of five marker files to ``<data_dir>`` (the
settings folder):

* ``.restart_requested`` — launcher restarts the manager.
* ``.restart_worker_requested`` — launcher restarts the worker.
* ``.quit_requested`` — launcher terminates the manager only, or the
  entire application (target = ``"manager"`` or ``"all"``).
* ``.login_start_requested`` — the Start at login item (FR-AL-6), target ``"on"`` or ``"off"``.
* ``.reset_requested`` — Reset setup (FR-RS-1), target ``"all"`` only.
  The launcher acts on it in ``RUNNING`` and ``FAILED`` only, and drops
  one made before it entered that state or more than 30 s old.

Each marker is written atomically via a tempfile in the same directory
followed by ``os.replace`` (cross-platform atomic rename).  The payload
carries an HMAC-validated secret, the tray PID, the action (which must
match the marker's file name), the target, and an ISO-8601 timestamp;
the launcher verifies all five on read (``launcher.tray_ipc``).

See tray spec FR-20 / FR-20a / FR-20b / FR-20c.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

from shared.launcher_names import (MARKER_LOGIN_START, MARKER_QUIT, MARKER_RESET, MARKER_RESTART,
                                   MARKER_RESTART_WORKER)

logger = logging.getLogger(__name__)

ENV_SECRET = "SETHLANS_TRAY_IPC_SECRET"


# Marker file name -> the ``action`` the launcher expects in its payload,
# and the targets ``launcher.tray_ipc`` accepts for it.
_ACTIONS = {MARKER_RESTART: "restart", MARKER_QUIT: "quit", MARKER_RESET: "reset",
            MARKER_RESTART_WORKER: "restart_worker", MARKER_LOGIN_START: "login_start"}
_TARGETS = {
    MARKER_RESTART: frozenset({"manager", "all"}),
    MARKER_QUIT: frozenset({"manager", "all"}),
    MARKER_RESET: frozenset({"all"}),
    MARKER_RESTART_WORKER: frozenset({"worker"}),
    MARKER_LOGIN_START: frozenset({"on", "off"}),
}


def marker_exists(data_dir: Path, name: str) -> bool:
    """Return True if ``<data_dir>/<name>`` exists."""
    return (data_dir / name).exists()


def _get_secret() -> str:
    secret = os.environ.get(ENV_SECRET, "")
    if not secret:
        logger.warning(
            "%s is unset; writing marker without launcher-validated "
            "secret (dev mode)", ENV_SECRET,
        )
    return secret


def _write_marker(data_dir: Path, name: str, target: str) -> Path:
    """Atomically write a marker file with the canonical envelope."""
    if target not in _TARGETS[name]:
        raise ValueError(
            f"Invalid IPC target {target!r}; must be one of "
            f"{sorted(_TARGETS[name])}",
        )
    data_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "secret": _get_secret(),
        "pid": os.getpid(),
        "action": _ACTIONS[name],
        "target": target,
        "requested_at": _dt.datetime.now(
            _dt.timezone.utc,
        ).isoformat(),
    }
    body = json.dumps(payload).encode("utf-8")
    fd, tmp = tempfile.mkstemp(
        prefix=f"{name}.tmp.", dir=str(data_dir),
    )
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
        if sys.platform != "win32":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        final = data_dir / name
        os.replace(tmp, str(final))
        logger.info("Wrote IPC marker %s (target=%s)", final, target)
        return final
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def request_restart(data_dir: Path, target: str = "manager") -> Path:
    """Write ``.restart_requested``: ``target="manager"`` (Restart manager) or ``"all"``
    (Restart in the FAILED menu)."""
    return _write_marker(data_dir, MARKER_RESTART, target)


def request_restart_worker(data_dir: Path) -> Path:
    """Write ``.restart_worker_requested`` (action ``restart_worker``, target ``worker``): Restart worker."""
    return _write_marker(data_dir, MARKER_RESTART_WORKER, "worker")


def request_quit(data_dir: Path, target: str = "all") -> Path:
    """Write ``.quit_requested`` with the given target.

    *target* must be either ``"all"`` (Quit Sethlans, in every menu) or
    ``"manager"`` (no menu item asks for it).
    """
    return _write_marker(data_dir, MARKER_QUIT, target)


def request_reset(data_dir: Path) -> Path:
    """Write ``.reset_requested`` (action ``reset``, target ``all``, a fresh
    ``requested_at``): Reset setup, after the person confirmed it."""
    return _write_marker(data_dir, MARKER_RESET, "all")


def request_login_start(data_dir: Path, enabled: bool) -> Path:
    """Write ``.login_start_requested`` (action ``login_start``, target ``on`` or ``off``): the tray's
    Start at login item (FR-AL-6)."""
    return _write_marker(data_dir, MARKER_LOGIN_START, "on" if enabled else "off")
