# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The editor's side of the background process (UP-SND-1 to -3).  No thread, no ``unreal``: the editor's tick
calls ``poll`` and ``deadline``, and none of them ever waits.

- ``engine_python``: Unreal's own Python from ``sys.base_prefix`` (never ``sys.executable``, which in the editor
  is ``UnrealEditor``).
- ``start``: makes ``<per-user folder>/outbox/<uuid4 hex>/`` (mode 0700), starts ``child_main.py`` with ``-I``
  (no shell, no console window on Windows, stdout and stderr to ``child.log``) and writes the request line.
  The ``Popen`` and the work folder go in a module-level registry for the whole action, so a dropped dialog
  object never closes the child's stdin (which would cancel it); one action at a time.
- ``poll``: at most every 0.25 s reads ``status.json`` (at most 1 MiB; a half-written or bad file is ignored) and
  returns the status when it is new.  Once the process has exited it returns the final status (a made-up
  ``failed`` or ``cancelled`` one when the child died before writing it) and drops the registry entry and the
  work folder.  A caller finishes when ``poll`` returned a status and ``is_running()`` is false.
- ``cancel`` writes ``cancel`` to the child once.  ``deadline`` terminates the child once, 5 s after a cancel
  (the request's own limit plus 10 s while the status says ``committing``: a create the manager may be
  making), and kills it once 5 s after that.  The editor never touches the share: a ``.part`` a forced stop left
  is remembered in ``stale-parts.json`` (``child_cleanup``) and every child deletes it first.
"""

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid

from . import child_cleanup, preflight
from .child_cleanup import ChildError
from .errors import AddonError

POLL_INTERVAL = 0.25
TERMINATE_AFTER = 5.0
KILL_AFTER = 5.0
COMMIT_MARGIN = 10.0
COMMIT_LIMIT = 60.0
ASSET_COMMIT_LIMIT = 180.0  # the asset form waits longer for its answer (``client.UPLOAD_ANSWER_TIMEOUT``)
KILL_WAIT = 2.0
STATUS_MAX_BYTES = 1024 * 1024
REQUEST_MAX_BYTES = 1024 * 1024
STATUS_NAME = "status.json"
LOG_NAME = "child.log"
CHILD_SCRIPT = ("sethlans_unreal", "core", "child_main.py")
STATES = ("running", "done", "failed", "cancelled")
NO_START_TEXT = "The background process could not be started."
TOO_LARGE_TEXT = "The request to the background process is too large."
DIED_TEXT = "The background process ended before it finished."
CANCELLED_TEXT = "Cancelled."
COMMITTING_TEXT = ("Stopped while the manager was creating a record; it may exist. "
                   "Check the project page before sending again.")
NO_RESULT_TEXT = ("The send finished but its result could not be read. "
                  "Check the project page before sending again.")
REDEEMING_TEXT = ("Stopped while the manager was redeeming the code; it may be used up. Get a new code on the "
                  "Connect Unreal page, and remove this computer there if it is listed.")
CANCELLING_TEXT = "Cancelling after the manager answers…"


@dataclasses.dataclass
class _Running:
    proc: object
    work: str
    request: dict
    folder: str
    last_poll: float | None = None
    seen_seq: int = 0
    last_status: dict | None = None
    cancel_at: float | None = None
    cancel_sent: bool = False
    terminated_at: float | None = None
    killed_at: float | None = None
    commit_seen_at: float | None = None


_registry = None
_lock = threading.Lock()


def engine_python(base_prefix, system=sys.platform):
    """Unreal's own Python for ``base_prefix`` (Linux and macOS: not verified until chunk 6)."""
    path = os.path.join(base_prefix, 'python.exe') if system == 'win32' else os.path.join(base_prefix, 'bin', 'python3')
    if not os.path.isfile(path):
        raise ChildError(f"Unreal's own Python was not found at {path}.")
    return path


def clean_outbox(per_user_folder, now=None, max_age=child_cleanup.OUTBOX_MAX_AGE):
    """Remove work folders older than an hour (not the one in use); the number removed."""
    keep = _registry.work if _registry is not None else None
    return child_cleanup.clean_outbox(per_user_folder, now, max_age, keep)


def is_running():
    """``True`` from ``start`` until ``poll`` has returned the final status."""
    return _registry is not None


def _stop(proc):
    """After a failed start: kill the child and wait a moment for it (this is not the tick)."""
    try:
        proc.kill()
        proc.wait(KILL_WAIT)
    except (OSError, subprocess.TimeoutExpired):
        pass


def start(request, plugin_python_dir, per_user_folder, *, python=None, popen=subprocess.Popen):
    """Start the child for ``request``; ``ChildError`` (UP-PF-E13's text) while another action runs."""
    global _registry
    with _lock:
        if _registry is not None:
            raise ChildError(preflight.TEXTS['UP-PF-E13'])
        line = json.dumps(request).encode('utf-8') + b"\n"
        if len(line) > REQUEST_MAX_BYTES:
            raise ChildError(TOO_LARGE_TEXT)
        interpreter = python or engine_python(sys.base_prefix)
        root = child_cleanup.checked_outbox(per_user_folder, request['project_dir'], create=True)
        work = os.path.join(root, uuid.uuid4().hex)
        os.mkdir(work, 0o700)
        argv = [interpreter, "-I", os.path.join(plugin_python_dir, *CHILD_SCRIPT), work]
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
        proc = None
        try:
            with open(os.path.join(work, LOG_NAME), 'wb') as log:
                proc = popen(argv, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, shell=False,
                             creationflags=flags)
            proc.stdin.write(line)
            proc.stdin.flush()
        except OSError:
            if proc is not None:
                _stop(proc)
            shutil.rmtree(work, ignore_errors=True)
            raise ChildError(NO_START_TEXT) from None
        _registry = _Running(proc, work, request, per_user_folder)


def read_status(work):
    """The status file's object, or ``None`` when it is missing, over 1 MiB, half written or not a status."""
    try:
        with open(os.path.join(work, STATUS_NAME), 'rb') as handle:
            raw = handle.read(STATUS_MAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > STATUS_MAX_BYTES:
        return None
    try:
        data = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get('state') not in STATES or type(data.get('seq')) is not int:
        return None
    return data


def _died(entry, code):
    """The final status of a child that exited without writing one."""
    last = entry.last_status or {}
    cancelled = entry.cancel_at is not None
    if last.get('committing'):
        error = REDEEMING_TEXT if last.get('stage') == 'redeem' else COMMITTING_TEXT
    elif code == 0:
        error = NO_RESULT_TEXT
    else:
        error = CANCELLED_TEXT if cancelled else DIED_TEXT
    state = 'cancelled' if cancelled and error in (CANCELLED_TEXT, COMMITTING_TEXT, REDEEMING_TEXT) else 'failed'
    return {'seq': last.get('seq', 0) + 1, 'state': state, 'stage': "", 'text': "", 'done_bytes': 0,
            'total_bytes': 0, 'findings': last.get('findings', []), 'result': last.get('result'), 'error': error,
            'partial_path': last.get('partial_path', ""), 'committing': False}


def _remember_part(entry):
    """A forced stop left a ``.part`` perhaps: note it in the local list; the next child deletes it."""
    status = read_status(entry.work) or entry.last_status or {}
    path, values = status.get('partial_path'), entry.request.get('values', {})
    if path and isinstance(path, str) and isinstance(values.get('share_folder'), str) \
            and isinstance(values.get('upload_folder'), str):
        try:
            child_cleanup.add_stale(entry.folder, entry.request['project_dir'], path, values['share_folder'],
                                    values['upload_folder'])
        except (OSError, ChildError, AddonError):
            pass


def _finish(entry):
    global _registry
    if entry.terminated_at is not None:
        _remember_part(entry)
    try:
        entry.proc.stdin.close()
    except OSError:
        pass
    shutil.rmtree(entry.work, ignore_errors=True)
    with _lock:
        _registry = None


def poll(now=None):
    """The newest status (``None`` when nothing is new or it is not time); the final one after the exit."""
    entry = _registry
    if entry is None:
        return None
    now = time.monotonic() if now is None else now
    code = entry.proc.poll()
    exited = code is not None
    if not exited and entry.last_poll is not None and now - entry.last_poll < POLL_INTERVAL:
        return None
    entry.last_poll = now
    status = read_status(entry.work)
    if status is not None and status['seq'] >= entry.seen_seq:
        entry.last_status = status
        if status.get('committing'):
            entry.commit_seen_at = now
    if not exited:
        if status is None or status['seq'] == entry.seen_seq:
            return None
        entry.seen_seq = status['seq']
        return status
    final = entry.last_status
    if final is None or final['state'] == 'running':
        final = _died(entry, code)
    _finish(entry)
    return final


def cancel(now=None):
    """Ask the child to cancel (``cancel`` on its stdin, once); ``False`` when none runs."""
    entry = _registry
    if entry is None:
        return False
    if entry.cancel_sent:
        return True
    entry.cancel_sent = True
    entry.cancel_at = time.monotonic() if now is None else now
    try:
        entry.proc.stdin.write(b"cancel\n")
        entry.proc.stdin.flush()
    except OSError:  # the child already ended
        pass
    return True


def _terminate_at(entry):
    """When to terminate: while a create the manager may be making is running, that request's limit plus 10 s
    after the cancel; otherwise 5 s after the later of the cancel and the last time ``committing`` was seen."""
    last = entry.last_status or {}
    if last.get('committing'):
        limit = ASSET_COMMIT_LIMIT if last.get('stage') == 'asset' else COMMIT_LIMIT
        return entry.cancel_at + limit + COMMIT_MARGIN
    return max(entry.cancel_at, entry.commit_seen_at or entry.cancel_at) + TERMINATE_AFTER


def deadline(now=None):
    """From the tick: terminate the child once after a cancel, kill it once 5 s later; never waits."""
    entry = _registry
    if entry is None or entry.cancel_at is None or entry.proc.poll() is not None:
        return
    now = time.monotonic() if now is None else now
    if entry.terminated_at is None:
        if now >= _terminate_at(entry):
            entry.proc.terminate()
            entry.terminated_at = now
    elif entry.killed_at is None and now - entry.terminated_at >= KILL_AFTER:
        entry.proc.kill()
        entry.killed_at = now
