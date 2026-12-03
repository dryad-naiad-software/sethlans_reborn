# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Low-level Caddy subprocess operations (spawn / signal / kill).

Platform-specific hardening lives here so the supervisor loop in
``supervisor.py`` reads as pure lifecycle logic.
"""

from __future__ import annotations

import logging
import os
import platform
import signal
import subprocess
import sys
from pathlib import Path

from shared import win_job

logger = logging.getLogger(__name__)


# Windows Job Object (issue #108). The launcher attaches every spawned
# Caddy to one Job with KILL_ON_JOB_CLOSE (``shared.win_job``). When the
# launcher process exits (normally, via taskkill, or via a crash) the
# kernel closes the handle and kills every attached Caddy: the Windows
# analogue of the Linux ``PR_SET_PDEATHSIG`` path below.
#
# The handle is created lazily on the first Windows spawn, cached for
# the lifetime of the Python process, and never closed by us — the
# kernel closing it is what triggers the kill-on-close behaviour.
_windows_job_handle = None


def set_linux_pdeathsig() -> None:
    """On Linux, set PR_SET_PDEATHSIG(SIGTERM) so Caddy dies with us.

    Called as part of a POSIX ``preexec_fn``. On non-Linux POSIX
    (macOS, BSD) this is a silent no-op — ``prctl`` is a Linux-only
    syscall.
    """
    if sys.platform != "linux":
        return
    try:
        import ctypes
        PR_SET_PDEATHSIG = 1
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
    except Exception:  # pragma: no cover - defensive
        pass


def posix_preexec() -> None:  # pragma: no cover - exercised in child process
    """POSIX preexec: new session + pdeathsig on Linux."""
    os.setsid()
    set_linux_pdeathsig()


def _ensure_windows_job_handle():
    """Lazily create the launcher-owned Job. Returns its handle or None.

    Caches the handle in ``_windows_job_handle``. ``None`` on any
    failure (``win_job`` logs why); the caller continues (best-effort
    per spec FR-4) and the next spawn tries again.
    """
    global _windows_job_handle
    if _windows_job_handle is not None:
        return _windows_job_handle
    handle = win_job.create_job()
    if handle is None:
        logger.warning("Caddy orphan prevention disabled (no Job Object).")
        return None
    _windows_job_handle = handle
    return handle


def _attach_to_windows_job(proc: subprocess.Popen) -> None:
    """Attach ``proc`` to the launcher-owned Windows Job Object.

    Best-effort per spec FR-4: any failure is logged as a warning but
    never raised. The Caddy child stays alive either way; only the
    orphan-prevention guarantee is lost. The Job is never closed by
    Python — the kernel closes it when the launcher process exits, and
    that close is what triggers ``KILL_ON_JOB_CLOSE``.
    """
    job_handle = _ensure_windows_job_handle()
    if job_handle is None:
        return
    if not win_job.assign_process(job_handle, proc):
        logger.warning("Caddy will not be killed automatically when launcher exits.")


def spawn(
    binary_path: Path,
    caddyfile_path: Path,
    env: "dict[str, str] | None" = None,
) -> subprocess.Popen:
    """Spawn Caddy in a platform-appropriate process group.

    List-form argv; ``shell=True`` is never used. On POSIX a new
    session is created via ``preexec_fn`` so the group can be signalled
    as a unit at shutdown. On Windows ``CREATE_NEW_PROCESS_GROUP``
    enables delivery of ``CTRL_BREAK_EVENT`` and the child is attached
    to a launcher-owned Job Object so the kernel kills it if the
    launcher dies abnormally (issue #108).

    :param env: optional environment mapping passed to the child. When
        ``None`` the child inherits the parent environment. When a dict
        is supplied, it is merged **on top of** the parent environment
        so Caddy still sees ``PATH`` / ``HOME`` / etc. while picking up
        the Sethlans-specific ``{$VAR}`` placeholder substitutions the
        Docker Caddyfile depends on.
    """
    argv = [
        str(binary_path),
        "run",
        "--config", str(caddyfile_path),
        "--adapter", "caddyfile",
    ]
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
    }
    if env is not None:
        merged = dict(os.environ)
        merged.update(env)
        kwargs["env"] = merged
    if platform.system() == "Windows":
        # CREATE_NEW_PROCESS_GROUP keeps the CTRL_BREAK_EVENT seam used by
        # signal_graceful_stop. CREATE_NO_WINDOW suppresses the console
        # window Windows would otherwise allocate — the launcher is a
        # windowed (no-console) app, so without this flag the OS spawns
        # a fresh console for caddy.exe and pops it on the desktop.
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        kwargs["creationflags"] = flags
    else:
        kwargs["preexec_fn"] = posix_preexec
    logger.info("Spawning Caddy: %s", " ".join(argv))
    proc = subprocess.Popen(argv, **kwargs)  # nosec B603 - list-form
    if platform.system() == "Windows":
        # Post-spawn attach. Safe for Caddy because it does not fork
        # grandchildren under normal operation; the race window
        # between Popen return and Job assignment is negligible.
        _attach_to_windows_job(proc)
    return proc


def signal_graceful_stop(proc: subprocess.Popen) -> None:
    """Send the platform-appropriate graceful-stop signal."""
    try:
        if platform.system() == "Windows":
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, OSError) as exc:
        logger.debug("Caddy already exited before signal: %s", exc)


def force_kill(proc: subprocess.Popen) -> None:
    """Hard-kill Caddy (SIGKILL on POSIX, TerminateProcess on Windows)."""
    try:
        if platform.system() == "Windows":
            proc.kill()
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, OSError) as exc:
        logger.debug("Caddy already exited before kill escalation: %s", exc)
