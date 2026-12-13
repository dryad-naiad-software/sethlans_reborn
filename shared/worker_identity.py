# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's identity keys in its ``config.json`` (worker management WM-ID-1, WM-NM-5).

``machine_id``, ``worker_uuid``, ``worker_name``, ``name_request`` and
``name_request_last_seq`` are top-level keys of the worker's ``config.json``,
never inside ``manager``. This module is the one accessor for ``machine_id``
and the name request, for the worker (page thread, enrollment, setup apply)
and for the manager, which writes the local worker's ``config.json``
(``first_start/local_worker.py``, ``filesystem_trust``) and so cannot import
the worker package.

Every read here is strict and runs under ``shared.config_lock``: a file that
exists but cannot be read or parsed raises :class:`WorkerIdentityError` and
nothing is written, so an unreadable file is never replaced by a new identity.
The machine id is never logged.
"""
import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Callable, Optional

from shared.config_lock import CrossProcessLock, lock_path_for
from shared.settings_file_io import read_limited, replace_with_retry
from shared.worker_names import is_clean_name

MAX_CONFIG_BYTES = 16 * 1024 * 1024
MAX_SEQ = 2 ** 63 - 1
# Top-level keys a merge of the manager's write keeps (WM-NM-5).
IDENTITY_KEYS = ("machine_id", "worker_uuid", "worker_name", "name_request", "name_request_last_seq")

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # canonical lowercase


class WorkerIdentityError(OSError):
    """``config.json`` exists but cannot be read, parsed or used; nothing was written."""


def is_canonical_uuid(value) -> bool:
    """Whether ``value`` is a canonical lowercase hyphenated UUID (full match): the shape check for a worker uuid."""
    return isinstance(value, str) and UUID_RE.fullmatch(value) is not None


def seq_is_valid(value) -> bool:
    """A strict JSON integer from 1 to 2^63 - 1 (WM-NM-6); a boolean is not one."""
    return type(value) is int and 1 <= value <= MAX_SEQ


def read_strict(config_path) -> dict:
    """The top-level object of ``config_path`` ({} when the file is missing); raises :class:`WorkerIdentityError`.

    The caller holds the config lock.
    """
    path = Path(config_path)
    try:
        raw = read_limited(path, MAX_CONFIG_BYTES)
        if len(raw) > MAX_CONFIG_BYTES:
            raise OSError(f"{path.name} is larger than {MAX_CONFIG_BYTES} bytes")
        data = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as error:  # ValueError: JSONDecodeError, UnicodeDecodeError
        raise WorkerIdentityError(f"could not read {path.name}: {error}") from error
    if not isinstance(data, dict):
        raise WorkerIdentityError(f"{path.name} does not hold a JSON object")
    return data


def write_atomic(config_path, data: dict) -> None:
    """Write ``data`` to ``config_path``: temp file, ``fsync``, replace; owner-only (``0600``) on POSIX.

    The caller holds the config lock. On Windows the folder's ACL restricts the file, as for the worker's
    own writes.
    """
    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".config_", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def locked(config_path) -> CrossProcessLock:
    """The shared config lock of ``config_path`` (``config.json.lock`` beside it)."""
    return CrossProcessLock(lock_path_for(config_path))


def ensure_machine_id(data: dict) -> bool:
    """Put a new ``machine_id`` into ``data`` when it has none; ``True`` when one was made.

    A stored value that is not a canonical lowercase UUID raises :class:`WorkerIdentityError`: the id
    never changes for an install, so it is not replaced.
    """
    stored = data.get("machine_id")
    if stored is None:
        data["machine_id"] = str(uuid.uuid4())
        return True
    if not is_canonical_uuid(stored):
        raise WorkerIdentityError("the stored machine id is not a canonical lowercase UUID")
    return False


def update_locked(config_path, change: Callable[[dict], bool]) -> dict:
    """Strict read, ``change(data)`` and, when it returns true, one atomic write; all under the lock."""
    with locked(config_path):
        data = read_strict(config_path)
        if change(data):
            write_atomic(config_path, data)
        return data


def get_or_create_machine_id(config_path) -> str:
    """The install's machine id; made and stored once when ``config_path`` has none (WM-ID-1).

    Read and write both happen under the shared config lock, so two callers (the page thread, enrollment,
    ``--setup-apply``, the manager) end up with the one stored value. Never cached by the caller before
    this returns; never logged.
    """
    return update_locked(config_path, ensure_machine_id)["machine_id"]


def request_from(data: dict) -> Optional[dict]:
    """The ``{"seq", "name"}`` of ``data["name_request"]``, or ``None`` when absent or not well formed."""
    stored = data.get("name_request")
    if (isinstance(stored, dict) and seq_is_valid(stored.get("seq")) and is_clean_name(stored.get("name"))):
        return {"seq": stored["seq"], "name": stored["name"]}
    return None


def read_name_request(config_path) -> Optional[dict]:
    """The pending name request ``{"seq", "name"}`` of ``config_path``, or ``None`` (one strict read)."""
    with locked(config_path):
        return request_from(read_strict(config_path))
