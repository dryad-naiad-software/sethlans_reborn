# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The packing child, parent side (BA-PK-1).

A background Blender makes a packed copy of the saved file, so the open
session and the file on disk are never changed:

- ``child_argv``: the fixed argument list (no shell); ``--python-exit-code``
  comes before ``--python``, so an exception in the script exits 3.
- ``run_child``: stdout and stderr go to ``pack.log`` in the work folder
  (never an undrained pipe); killed after 15 minutes or at once on cancel.
- ``read_report``: the report must be a JSON object with exactly the keys
  ``blender``, ``scene``, ``pack_errors``, ``leftover``, ``refused``,
  ``truncated``, of the right types, at most 500 entries per list and 1024
  characters per string; each leftover exactly ``path``, ``kind``, ``raw``,
  ``library`` (texts), ``sequence`` (``""``, ``"image"``, ``"frame"``) and
  ``tree`` (a boolean).
- ``check_output``: the copy exists, is not empty and starts with a
  ``.blend`` magic (``BLENDER``, gzip, zstd).
- Work folders are ``<user folder>/outbox/<uuid4 hex>/``: removed when the
  task ends; ``clean_outbox`` removes ones older than an hour (``register()``).
  Both check the user folder (``store.check_folder``) and refuse an
  ``outbox`` that is a link or junction, so nothing outside the add-on's
  folder is ever created in or deleted.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import time
import uuid

from . import store
from .errors import AddonError, Cancelled, PackError, clean_text

PACK_TIMEOUT = 15 * 60
POLL_SECONDS = 0.2
REMOVE_ATTEMPTS = 10
REMOVE_PAUSE = 0.1
OUTBOX_MAX_AGE = 60 * 60
EXIT_SCRIPT_ERROR = 3
MAX_ENTRIES = 500
MAX_CHARS = 1024
MAX_REPORT_BYTES = 4 * 1024 * 1024
LOG_TAIL_LINES = 20
REPORT_KEYS = frozenset({'blender', 'scene', 'pack_errors', 'leftover', 'refused', 'truncated'})
LEFTOVER_KEYS = frozenset({'path', 'kind', 'raw', 'library', 'sequence', 'tree'})
SEQUENCE_RULES = frozenset({'', 'image', 'frame'})
KIND_RE = re.compile(r"[a-z_]{1,32}")
BLEND_MAGICS = (b"BLENDER", b"\x1f\x8b", b"\x28\xb5\x2f\xfd")
OUTBOX = "outbox"
OUT_NAME, REPORT_NAME, LOG_NAME = "packed.blend", "report.json", "pack.log"
TIMEOUT_TEXT = "Packing took longer than 15 minutes."
LINKED_TEXT = "The add-on's outbox folder is a link; remove {root} and send again."
WORKDIR_RE = re.compile(r"[0-9a-f]{32}")
_REPARSE_POINT = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def child_argv(binary_path, blend_path, script_path, out_blend, report_path, user_folder):
    """The child's argument list (BA-PK-1)."""
    return [
        os.fspath(binary_path), "--background", "--factory-startup", "--disable-autoexec", "--offline-mode",
        os.fspath(blend_path), "--python-exit-code", str(EXIT_SCRIPT_ERROR), "--python", os.fspath(script_path),
        "--", os.fspath(out_blend), os.fspath(report_path), os.fspath(user_folder),
    ]


def outbox_root(user_folder):
    """``<user folder>/outbox``."""
    return os.path.join(os.fspath(user_folder), OUTBOX)


def _real_dir(info):
    """``True`` for a directory that is not a link, a junction or another reparse point."""
    return (stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
            and not getattr(info, 'st_file_attributes', 0) & _REPARSE_POINT)


def checked_outbox(user_folder, create=False):
    """``<user folder>/outbox`` when it is safe, ``None`` when it does not exist.

    The user folder must pass ``store.check_folder`` (``StoreRefused``);
    the outbox must be a real directory whose real path is the user
    folder's real path plus ``outbox`` (else ``AddonError``).
    """
    store.check_folder(user_folder)
    root = outbox_root(user_folder)
    if create:
        os.makedirs(root, mode=0o700, exist_ok=True)
    try:
        info = os.lstat(root)
    except FileNotFoundError:
        return None
    expected = os.path.join(os.path.realpath(os.fspath(user_folder)), OUTBOX)
    if not _real_dir(info) or os.path.normcase(os.path.realpath(root)) != os.path.normcase(expected):
        raise AddonError(LINKED_TEXT.format(root=root))
    return root


def make_workdir(user_folder):
    """A new ``<user folder>/outbox/<uuid4 hex>/`` folder (``StoreRefused`` or ``AddonError`` when unsafe)."""
    path = os.path.join(checked_outbox(user_folder, create=True), uuid.uuid4().hex)
    os.mkdir(path, 0o700)
    return path


def touch_workdir(workdir):
    """Mark a work folder as in use, so ``clean_outbox`` in another Blender leaves it alone."""
    try:
        os.utime(workdir)
    except OSError:
        pass


def workdir_files(workdir):
    """``(packed copy, report, log)`` paths in a work folder."""
    return tuple(os.path.join(workdir, name) for name in (OUT_NAME, REPORT_NAME, LOG_NAME))


def remove_workdir(workdir, attempts=REMOVE_ATTEMPTS):
    """Remove a work folder and everything in it (links are removed, never followed).

    Windows may hold a killed child's log file open for a moment, so the
    removal is tried a few times; a folder still left is removed by
    ``clean_outbox`` at the next register.  ``True`` when it is gone.
    """
    for attempt in range(attempts):
        shutil.rmtree(workdir, ignore_errors=True)
        if not os.path.exists(workdir):
            return True
        if attempt + 1 < attempts:
            time.sleep(REMOVE_PAUSE)
    return False


def clean_outbox(user_folder, max_age=OUTBOX_MAX_AGE, now=None):
    """Remove work folders older than ``max_age`` seconds; the number removed.

    Does nothing when the user folder is refused or the outbox is a link.
    Only real directories named like ``make_workdir``'s (32 lowercase hex)
    are removed.
    """
    try:
        root = checked_outbox(user_folder)
        entries = list(os.scandir(root)) if root else []
    except (AddonError, OSError):
        return 0
    now = time.time() if now is None else now
    removed = 0
    for entry in entries:
        if not WORKDIR_RE.fullmatch(entry.name):
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if _real_dir(info) and now - info.st_mtime > max_age:
            shutil.rmtree(entry.path, ignore_errors=True)
            removed += 1
    return removed


def _kill(proc):
    try:
        proc.kill()
    except OSError:
        pass
    proc.wait()


def run_child(argv, log_path, cancel_event, timeout=PACK_TIMEOUT, clock=time.monotonic,
              popen=subprocess.Popen, on_start=None):
    """Run the child to its end and return its exit code.

    Raises ``Cancelled`` (child killed) when ``cancel_event`` is set, and
    ``AddonError`` (child killed) after ``timeout`` seconds of ``clock``.
    ``on_start(proc)`` lets the caller keep the process, so unregister can
    kill it.
    """
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    with open(log_path, 'wb') as log:
        try:
            proc = popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                         shell=False, creationflags=flags)
        except OSError as exc:
            raise PackError(f"Blender could not be started ({exc.strerror or exc.__class__.__name__}).") from None
        if on_start is not None:
            on_start(proc)
        started = clock()
        while True:
            try:
                return proc.wait(timeout=POLL_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            if cancel_event.is_set():
                _kill(proc)
                raise Cancelled()
            if clock() - started > timeout:
                _kill(proc)
                raise AddonError(TIMEOUT_TEXT)


def log_tail(log_path, lines=LOG_TAIL_LINES):
    """The last ``lines`` lines of the child's log, each cleaned by the text rule."""
    try:
        with open(log_path, 'rb') as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 64 * 1024))
            text = handle.read().decode('utf-8', errors='replace')
    except OSError:
        return ''
    tail = [clean_text(line) for line in text.splitlines()[-lines:]]
    return '\n'.join(line for line in tail if line)


def _short_str(value):
    return isinstance(value, str) and len(value) <= MAX_CHARS


def _str_list(value):
    return isinstance(value, list) and len(value) <= MAX_ENTRIES and all(_short_str(v) for v in value)


def _leftover_ok(entry):
    return (isinstance(entry, dict) and set(entry) == LEFTOVER_KEYS and _short_str(entry['path'])
            and isinstance(entry['kind'], str) and KIND_RE.fullmatch(entry['kind']) is not None
            and _short_str(entry['raw']) and _short_str(entry['library'])
            and isinstance(entry['sequence'], str) and entry['sequence'] in SEQUENCE_RULES
            and isinstance(entry['tree'], bool))


def check_report(data):
    """The reason a report breaks the schema, or ``None`` when it is good."""
    if not isinstance(data, dict):
        return "the report is not a JSON object"
    if set(data) != REPORT_KEYS:
        return "the report's keys are wrong"
    if not _short_str(data['blender']) or not _short_str(data['scene']):
        return "the report's 'blender' or 'scene' is not a short text"
    if not _str_list(data['pack_errors']) or not _str_list(data['refused']):
        return "the report's 'pack_errors' or 'refused' is not a list of short texts"
    if not isinstance(data['truncated'], bool):
        return "the report's 'truncated' is not true or false"
    leftover = data['leftover']
    if not isinstance(leftover, list) or len(leftover) > MAX_ENTRIES or not all(_leftover_ok(e) for e in leftover):
        return "the report's 'leftover' is not a list of path and kind entries"
    return None


def read_report(report_path):
    """The child's checked report, or ``PackError``."""
    try:
        with open(report_path, 'rb') as handle:
            raw = handle.read(MAX_REPORT_BYTES + 1)
    except OSError:
        raise PackError("Blender wrote no report.") from None
    if len(raw) > MAX_REPORT_BYTES:
        raise PackError("the report is too large")
    try:
        data = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise PackError("the report is not JSON") from None
    reason = check_report(data)
    if reason:
        raise PackError(reason)
    return data


def check_output(out_blend):
    """The copy's size in bytes, or ``PackError`` when it is missing, empty or not a ``.blend``."""
    try:
        size = os.path.getsize(out_blend)
        with open(out_blend, 'rb') as handle:
            head = handle.read(8)
    except OSError:
        raise PackError("Blender wrote no packed copy.") from None
    if size == 0 or not head.startswith(BLEND_MAGICS):
        raise PackError("the packed copy is not a .blend file")
    return size


def exit_failure(code, log_path):
    """The ``PackError`` for a child that exited with ``code``, with the log's last lines."""
    what = "the packing script failed" if code == EXIT_SCRIPT_ERROR else f"Blender exited with code {code}"
    return PackError(f"{what}.", log_tail(log_path))
