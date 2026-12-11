# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``connection.json``: the manager address, its pinned fingerprint and this
computer's token (BA-NET-6, BA-NET-7, BA-NET-8).

The folder is the client's user folder; the caller finds it and passes it
in.  Before any read or write it is checked (``check_folder``): its real
path must lie inside the user's home (on Windows also ``%APPDATA%`` or
``%LOCALAPPDATA%``), compared by path parts, and on POSIX it must be owned
by the user and not group- or other-writable.  A refused folder raises
``StoreRefused``; its file is neither used nor deleted.

The file is written to a randomly named temporary file in the same folder
and moved with ``os.replace``; on POSIX it is created with
``O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW`` and mode ``0o600``.  A missing
or unreadable file means "not connected"; a malformed one is deleted.
The token is never logged or put in a message.
"""

import dataclasses
import json
import os
import re
import secrets
import threading
import time

from .errors import StoreRefused
from .pairing import AddressError, normalize_address
from .tls_client import is_fingerprint

STORE_NAME = "connection.json"
STORE_VERSION = 1
MAX_STORE_BYTES = 64 * 1024
TOKEN_RE = re.compile(r"sbt_[A-Za-z0-9_-]{1,60}")
TMP_RE = re.compile(r"\.connection\.json\.[0-9a-f]{16}\.tmp")
STALE_TMP_AGE = 60
REPLACE_RETRY_SECONDS = 2.0
REPLACE_RETRY_PAUSE = 0.05
KEYS = frozenset({'version', 'manager_url', 'fingerprint', 'token', 'token_id', 'username', 'computer_name'})

OUTSIDE_TEXT = (
    "The folder {folder} is outside your user profile; "
    "other users of this computer could read the Sethlans token there."
)
SHARED_TEXT = (
    "The folder {folder} is not yours alone; "
    "other users of this computer could read or change the Sethlans token there."
)

_lock = threading.Lock()
_pause = threading.Event()  # never set: ``wait`` is the pause between two tries of a move
_O_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_O_BINARY = getattr(os, 'O_BINARY', 0)


@dataclasses.dataclass(frozen=True)
class Connection:
    """The stored connection; ``token`` is ``None`` after the manager revoked it."""

    manager_url: str
    fingerprint: str
    token: str | None = dataclasses.field(default=None, repr=False)
    token_id: int | None = None
    username: str = ''
    computer_name: str = ''

    @property
    def has_token(self):
        return bool(self.token)


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def is_inside(path, root):
    """``True`` when ``path`` lies in ``root`` (real paths, compared by parts, never by text prefix)."""
    if not root:
        return False
    path_n, root_n = _norm(path), _norm(root)
    try:
        return os.path.commonpath([path_n, root_n]) == root_n
    except ValueError:  # different drives, or a relative path against an absolute one
        return False


def allowed_roots():
    """The folders a store may lie in: the home folder, and on Windows the two profile data folders."""
    roots = [os.path.expanduser("~")]
    if os.name == 'nt':
        roots += [os.environ.get('APPDATA', ''), os.environ.get('LOCALAPPDATA', '')]
    return [root for root in roots if root and root != "~"]


def check_folder(folder):
    """Raise ``StoreRefused`` unless ``folder`` is safe for the token (BA-NET-6)."""
    folder = os.fspath(folder)
    if not any(is_inside(folder, root) for root in allowed_roots()):
        raise StoreRefused(OUTSIDE_TEXT.format(folder=folder))
    if os.name != 'nt':
        try:
            info = os.stat(folder)
        except OSError:
            raise StoreRefused(SHARED_TEXT.format(folder=folder)) from None
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise StoreRefused(SHARED_TEXT.format(folder=folder))


def _path(folder):
    return os.path.join(os.fspath(folder), STORE_NAME)


def _parse(data):
    """A ``Connection`` from the file's JSON, or ``None`` when it is malformed."""
    if not isinstance(data, dict) or set(data) != KEYS:
        return None
    if type(data['version']) is not int or data['version'] != STORE_VERSION:  # ``true`` is not 1
        return None
    url, fingerprint, token = data['manager_url'], data['fingerprint'], data['token']
    try:
        if not isinstance(url, str) or normalize_address(url) != url:
            return None
    except AddressError:
        return None
    token_id = data['token_id']
    if not is_fingerprint(fingerprint) or not (token is None or (isinstance(token, str) and TOKEN_RE.fullmatch(token))):
        return None
    if token_id is not None and (not isinstance(token_id, int) or isinstance(token_id, bool)):
        return None
    username, computer = data['username'], data['computer_name']
    if not isinstance(username, str) or not isinstance(computer, str) or len(username) > 150 or len(computer) > 64:
        return None
    return Connection(url, fingerprint, token, token_id, username, computer)


def _read_raw(path):
    """The file's bytes; ``None`` when missing or unreadable; ``b''`` for a link (treated as malformed)."""
    if os.path.islink(path):
        return b''
    try:
        fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_BINARY)
    except FileNotFoundError:
        return None
    except OSError:
        return b'' if os.path.islink(path) else None
    with os.fdopen(fd, 'rb') as handle:
        return handle.read(MAX_STORE_BYTES + 1)


def _remove(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def load(folder):
    """The stored ``Connection``, or ``None`` when not connected; ``StoreRefused`` for an unsafe folder."""
    check_folder(folder)
    path = _path(folder)
    with _lock:
        raw = _read_raw(path)
        if raw is None:
            return None
        try:
            found = _parse(json.loads(raw.decode('utf-8'))) if len(raw) <= MAX_STORE_BYTES else None
        except (UnicodeDecodeError, ValueError, RecursionError):
            found = None
        if found is None:
            _remove(path)
        return found


def _replace(tmp, path):
    """``os.replace``, tried again for up to 2 s while ``PermissionError`` says another process has the file open
    (Windows); any other error, or the last ``PermissionError``, is raised."""
    end = time.monotonic() + REPLACE_RETRY_SECONDS
    while True:
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
            _pause.wait(REPLACE_RETRY_PAUSE)


def _write(folder, connection):
    data = {
        'version': STORE_VERSION, 'manager_url': connection.manager_url, 'fingerprint': connection.fingerprint,
        'token': connection.token, 'token_id': connection.token_id, 'username': connection.username,
        'computer_name': connection.computer_name,
    }
    payload = json.dumps(data, indent=2).encode('utf-8')
    tmp = os.path.join(os.fspath(folder), f".{STORE_NAME}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_NOFOLLOW | _O_BINARY, 0o600)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _replace(tmp, _path(folder))
    except BaseException:
        _remove(tmp)
        raise


def save(folder, connection):
    """Write ``connection`` atomically (``StoreRefused`` for an unsafe folder)."""
    if _parse({**dataclasses.asdict(connection), 'version': STORE_VERSION}) is None:
        raise ValueError("The connection to store is malformed.")
    check_folder(folder)
    with _lock:
        _write(folder, connection)


def forget_token(folder):
    """Remove the token only; the address and fingerprint stay for the next Connect (BA-NET-8)."""
    check_folder(folder)
    with _lock:
        raw = _read_raw(_path(folder))
        try:
            found = _parse(json.loads(raw.decode('utf-8'))) if raw else None
        except (UnicodeDecodeError, ValueError, RecursionError):
            found = None
        if found is None:
            _remove(_path(folder))
            return
        _write(folder, dataclasses.replace(found, token=None, token_id=None))


def delete(folder):
    """Delete the store file (Disconnect, BA-NET-7)."""
    check_folder(folder)
    with _lock:
        _remove(_path(folder))


def remove_stale_tmp(folder, max_age=STALE_TMP_AGE, now=None):
    """Remove temporary store files left by an interrupted write (``register()``); the number removed.

    Only names this module writes (``.connection.json.<16 hex>.tmp``) older
    than ``max_age`` seconds are removed; a link is removed, never followed.
    """
    check_folder(folder)
    now = time.time() if now is None else now
    removed = 0
    with _lock:
        try:
            entries = list(os.scandir(os.fspath(folder)))
        except OSError:
            return 0
        for entry in entries:
            if not TMP_RE.fullmatch(entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
                if now - info.st_mtime > max_age and not entry.is_dir(follow_symlinks=False):
                    os.unlink(entry.path)
                    removed += 1
            except OSError:
                continue
    return removed
