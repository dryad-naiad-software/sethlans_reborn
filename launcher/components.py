# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Starting the launcher's children, and why one stopped (FR-LN-1, -6, -7).

Every child gets :func:`launcher.child_env.child_env`: no setup secrets,
the settings location exported, plus its own ``extra``. The manager, setup
mode, the worker and the tray also get the launcher's PID, which they watch
(``shared.launcher_watch``, #610); the unattended setup child does not.

* :func:`start_setup_mode`: ``run_manager --setup`` with
  ``SETHLANS_SETUP_PORT`` (added after the scrub).
* :func:`start_manager`: ``run_manager``; stderr goes to a file
  (``logs/manager-start.log``). A file, never a pipe: nothing drains a
  pipe, and a full one blocks the child's logging (issue #204). The file is new on each
  start and owner-only from birth, in an owner-only folder (it can name
  database hosts and users). ``SETHLANS_CONSOLE_LOG_LEVEL=WARNING`` keeps
  the manager's console log (its stderr) to warnings and errors, so the
  file stays small while the manager runs; the start-failure lines are
  not logging and are not affected. ``manager.log`` keeps the full log.
* :func:`start_worker`: ``run_worker`` with the web UI forced on; stderr
  goes to a file (``logs/worker-start.log``) the same way. The worker's
  Caddy inherits that stderr, so Caddy's own JSON log lines land in the
  file too.
* :func:`start_unattended_setup`: ``run_manager --setup --answers
  <file>`` (FR-UA-5), the one child given the ``SETHLANS_SETUP_*``
  values (FR-LN-7), with stdout piped for its one JSON result line
  (``launcher.unattended`` reads it to the end, so the pipe never fills)
  and no stdin.

A child with a start log also gets a reason file beside it
(:func:`reason_path`, named in ``SETHLANS_START_REASON_FILE``), removed
before each start. :func:`failure_reason` is what the child wrote there
(``shared.start_failure``, #359), cleaned by
``launcher.setup_state.clean_reason``; or a plain "stopped with exit code
N" when the file is missing or unusable. stderr is never read for it. The
reason ends up in ``setup/last_failure``, which setup mode summarizes on
its unauthenticated ``/api/health/``, so it is kept to one short line.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from pathlib import Path
from typing import BinaryIO, Mapping, Optional, Sequence

from launcher import child_stop, children_record, web_shutdown
from launcher.child_env import TRAY_SECRET_ENV, child_env
from launcher.component_paths import find_component_exe, popen_kwargs_for_component
from launcher.setup_state import clean_reason
from shared import owner_only_acl, proxy_trust, start_failure
from shared.frozen_paths import is_frozen
from shared.launcher_names import LAUNCHER_PID_ENV, WORKER_STOP_FILE_ENV, WORKER_STOP_FILE_NAME
from shared.manager_shutdown import REQUEST_FILE_ENV
from shared.settings_file_io import SettingsPermissionError, ensure_owner_only_dir

MANAGER_START_LOG = "manager-start.log"
WORKER_START_LOG = "worker-start.log"
SETUP_START_LOG = "setup-start.log"
SETUP_PORT_ENV = "SETHLANS_SETUP_PORT"
WORKER_UI_ENV = "SETHLANS_WORKER_UI_ENABLED"
CONSOLE_LOG_LEVEL_ENV = "SETHLANS_CONSOLE_LOG_LEVEL"
MANAGER_CONSOLE_LOG_LEVEL = "WARNING"


def open_owner_only_log(path: Path) -> BinaryIO:
    """A new, empty ``path``, owner-only from birth, open for writing.

    The folder is made owner-only when missing. An old file is removed
    first, so nothing of an earlier start survives. The file is created
    owner-only, checked, then opened again normally, so it can be read
    (View Logs) while the child writes to it.
    """
    path = Path(path)
    ensure_owner_only_dir(path.parent)
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    fd = owner_only_acl.create_owner_only_file(path)
    with open(fd, "wb", closefd=True):
        pass
    if not owner_only_acl.verify_owner_only(path):
        raise SettingsPermissionError(f"Could not make {path} owner-only")
    return open(path, "r+b")


def reason_path(stderr_path: Path) -> Path:
    """The reason file of the child whose stderr goes to ``stderr_path``."""
    return Path(stderr_path).with_suffix(".reason.json")


def start_component(
    component: str,
    args: Sequence[str] = (),
    extra_env: Optional[Mapping[str, str]] = None,
    stderr_path: Optional[Path] = None,
    pipe_stdout: bool = False,
    role: Optional[str] = None,
) -> subprocess.Popen:
    """Start ``component`` (``manager``, ``worker`` or ``tray``) with a scrubbed env.

    stdout and stderr go to ``DEVNULL`` (the tray inherits the
    launcher's), except stderr when ``stderr_path`` is given: a new
    owner-only file (:func:`open_owner_only_log`) receives it, and the
    child is told its reason file (:func:`reason_path`). With
    ``pipe_stdout`` stdout is a pipe the caller must read to the end, and
    stdin is ``DEVNULL``. The process is written into the launcher's record
    of its children as ``role`` (``component`` when not given, #610).
    """
    exe = find_component_exe(component)
    cmd = [str(exe)] if is_frozen() else [sys.executable, str(exe)]
    cmd.extend(args)
    inherit = component == "tray"
    stdout = None if inherit else subprocess.DEVNULL
    stdin = None
    if pipe_stdout:
        stdout, stdin = subprocess.PIPE, subprocess.DEVNULL
    stderr_file = None
    stderr = None if inherit else subprocess.DEVNULL
    if stderr_path is not None:
        stderr_file = open_owner_only_log(stderr_path)
        stderr = stderr_file
    try:
        if stderr_path is not None:
            reason_file = reason_path(stderr_path)
            reason_file.unlink(missing_ok=True)  # nothing of an earlier start survives
            extra_env = {**(extra_env or {}), start_failure.REASON_FILE_ENV: str(reason_file)}
        proc = subprocess.Popen(
            cmd, stdin=stdin, stdout=stdout, stderr=stderr, env=child_env(extra_env),
            **popen_kwargs_for_component(),
        )
    finally:
        if stderr_file is not None:
            stderr_file.close()  # the child holds its own copy
    children_record.note(role or component, proc)
    return proc


def _watched_env() -> dict:
    """What names this launcher to a child that watches it (#610)."""
    return {LAUNCHER_PID_ENV: str(os.getpid())}


def start_setup_mode(port: int, stderr_path: Optional[Path] = None) -> subprocess.Popen:
    """``run_manager --setup`` serving people on ``port`` (FR-LN-3).

    It gets the per-start proxy secret (issue #561), like the manager: it believes a
    forwarded client address only on a request that carries it.
    """
    extra = {SETUP_PORT_ENV: str(int(port)), **_watched_env()}
    secret = proxy_trust.configured_secret()
    if secret:
        extra[proxy_trust.SECRET_ENV] = secret
    return start_component("manager", ["--setup"], extra, stderr_path, role=children_record.SETUP)


def start_unattended_setup(answers: Path, setup_env: Mapping[str, str], stderr_path: Path) -> subprocess.Popen:
    """``run_manager --setup --answers <answers>`` with ``setup_env`` and stdout piped (FR-UA-5, FR-LN-7)."""
    return start_component(
        "manager", ["--setup", "--answers", str(answers)], setup_env, stderr_path, pipe_stdout=True,
        role=children_record.UNATTENDED_SETUP,
    )


def start_manager(stderr_path: Path) -> subprocess.Popen:
    """``run_manager``, its stderr in ``stderr_path``.

    It is told the file that says it was shut down in the web app (#887, ``launcher.web_shutdown``).
    """
    request_file = web_shutdown.new_request_file(Path(stderr_path).parent)
    extra = {CONSOLE_LOG_LEVEL_ENV: MANAGER_CONSOLE_LOG_LEVEL, REQUEST_FILE_ENV: str(request_file), **_watched_env()}
    secret = proxy_trust.configured_secret()
    if secret:  # only the manager and Caddy get it (issue #420)
        extra[proxy_trust.SECRET_ENV] = secret
    proc = start_component("manager", extra_env=extra, stderr_path=stderr_path)
    web_shutdown.mark_manager(proc, request_file)
    return proc


def start_worker(stderr_path: Path) -> subprocess.Popen:
    """``run_worker`` with the embedded web UI on (FR-10), its stderr in ``stderr_path`` (#489).

    On Windows it also gets the path of its stop file, beside the log (#250, ``launcher.child_stop``).
    """
    extra = {WORKER_UI_ENV: "true", **_watched_env()}
    stop_file = None
    if child_stop.USE_STOP_FILE:
        stop_file = Path(stderr_path).with_name(WORKER_STOP_FILE_NAME)
        stop_file.unlink(missing_ok=True)  # the request an earlier worker was given
        extra[WORKER_STOP_FILE_ENV] = str(stop_file)
    proc = start_component("worker", extra_env=extra, stderr_path=stderr_path)
    child_stop.mark_worker(proc, stop_file)
    return proc


def failure_reason(stderr_path: Optional[Path], exit_code: int, program: str = "The manager") -> str:
    """Why a child stopped: what it wrote in its reason file, else the exit code (see the module doc)."""
    if stderr_path is not None:
        reason = clean_reason(start_failure.read(reason_path(stderr_path)) or "")
        if reason:
            return reason
    return f"{program} stopped with exit code {exit_code}"


def start_tray(ipc_secret: str) -> subprocess.Popen:
    """The tray helper; the only child that gets the tray IPC secret (FR-LN-7)."""
    env = _watched_env()
    env[TRAY_SECRET_ENV] = ipc_secret
    return start_component("tray", extra_env=env)
