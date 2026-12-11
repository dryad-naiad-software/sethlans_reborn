# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The plugin's stored settings (UP-NET-3, UP-NET-5, UP-UI-7).

Every function takes ``(folder, project_dir, ...)`` and calls
``paths.check_folder`` first, so nothing is read or written in a refused
folder.  The connection (token) goes through the shared ``store``;
``settings.json`` (not secret) holds ``share_folder`` (a local folder or
empty) and ``upload_folder`` (a share-relative folder).  A missing,
unreadable or malformed ``settings.json`` gives the defaults and is left in
place.  The file is written through a random temporary file and
``os.replace``, mode ``0o600`` on POSIX.
"""

import dataclasses
import json
import ntpath
import os
import secrets
import stat
import sys
import threading

from . import paths, store
from .rules import validate_share_relpath, validate_unc_dir

SETTINGS_NAME = "settings.json"
SETTINGS_VERSION = 1
MAX_SETTINGS_BYTES = 64 * 1024
SHARE_FOLDER_MAX = 1024
UPLOAD_FOLDER_DEFAULT = "sethlans-uploads"
KEYS = frozenset({'version', 'share_folder', 'upload_folder'})

_lock = threading.Lock()
_O_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_O_BINARY = getattr(os, 'O_BINARY', 0)
_O_NONBLOCK = getattr(os, 'O_NONBLOCK', 0)


@dataclasses.dataclass(frozen=True)
class Settings:
    """``share_folder`` is empty until the artist saves one in Settings."""

    share_folder: str = ""
    upload_folder: str = UPLOAD_FOLDER_DEFAULT


def load_connection(folder, project_dir):
    """The stored ``store.Connection`` or ``None``."""
    paths.check_folder(folder, project_dir)
    return store.load(folder)


def save_connection(folder, project_dir, connection):
    paths.check_folder(folder, project_dir)
    store.save(folder, connection)


def forget_token(folder, project_dir):
    paths.check_folder(folder, project_dir)
    store.forget_token(folder)


def delete_connection(folder, project_dir):
    paths.check_folder(folder, project_dir)
    store.delete(folder)


def _check(share_folder, upload_folder):
    """Raise ``ValueError`` unless both values follow the rules."""
    if not isinstance(share_folder, str) or len(share_folder) > SHARE_FOLDER_MAX:
        raise ValueError(f"The share folder must be text of at most {SHARE_FOLDER_MAX} characters.")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in share_folder):
        raise ValueError("The share folder has a control character.")
    if share_folder and (not os.path.isabs(share_folder) or (os.name == 'nt' and not ntpath.splitdrive(share_folder)[0])):
        raise ValueError("The share folder must be empty or a full path.")
    if not isinstance(upload_folder, str):
        raise ValueError("The upload folder must be text.")
    validate_share_relpath(upload_folder, kind="dir")


def _parse(data):
    if not isinstance(data, dict) or set(data) != KEYS:
        return None
    if type(data['version']) is not int or data['version'] != SETTINGS_VERSION:
        return None
    try:
        _check(data['share_folder'], data['upload_folder'])
    except ValueError:
        return None
    return Settings(data['share_folder'], validate_share_relpath(data['upload_folder'], kind="dir"))


def _read_raw(path):
    """The file's bytes (at most one byte over the cap); ``None`` for a link, a file that is not a regular file
    (a FIFO or device), a missing file or any read error."""
    if os.path.islink(path):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_BINARY | _O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, 'rb') as handle:
            fd = -1
            return handle.read(MAX_SETTINGS_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def load_settings(folder, project_dir):
    """The saved ``Settings``, or the defaults for a missing, unreadable or malformed file."""
    paths.check_folder(folder, project_dir)
    with _lock:
        raw = _read_raw(os.path.join(folder, SETTINGS_NAME))
    if raw is None or len(raw) > MAX_SETTINGS_BYTES:
        return Settings()
    try:
        found = _parse(json.loads(raw.decode('utf-8')))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Settings()
    return found or Settings()


def save_settings(folder, project_dir, settings):
    """Write ``settings`` atomically; ``ValueError`` when a value breaks its rule (nothing is written)."""
    _check(settings.share_folder, settings.upload_folder)
    upload = validate_share_relpath(settings.upload_folder, kind="dir")
    paths.check_folder(folder, project_dir)
    data = {'version': SETTINGS_VERSION, 'share_folder': settings.share_folder, 'upload_folder': upload}
    payload = json.dumps(data, indent=2).encode('utf-8')
    tmp = os.path.join(folder, f".{SETTINGS_NAME}.{secrets.token_hex(8)}.tmp")
    with _lock:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_NOFOLLOW | _O_BINARY, 0o600)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, os.path.join(folder, SETTINGS_NAME))
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise


def share_folder_shown(settings, manager_share_root, system=sys.platform):
    """What Settings shows for the share folder: the saved one; else, on Windows, the manager's root
    when it passes the UNC rules (a pre-fill the artist confirms; never saved by this call); else ``""``."""
    if settings.share_folder:
        return settings.share_folder
    if system == 'win32' and manager_share_root:
        try:
            validate_unc_dir(manager_share_root)
        except ValueError:
            return ""
        return manager_share_root
    return ""
