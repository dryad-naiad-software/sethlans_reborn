# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Work folders and left-over ``.part`` files of the background process (UP-SND-1, UP-SND-3).

- ``checked_outbox``, ``clean_outbox``: the per-user folder's ``outbox`` (work folders named by 32 lowercase hex
  digits), never followed through a link; a work folder older than an hour is removed, except the one in use.
- ``add_stale``: the editor never touches the share.  A ``partial_path`` left by a forced stop is appended to
  ``<per-user folder>/stale-parts.json`` (local, at most 100 entries, each with its share and upload folder).
- ``delete_stale``: every child deletes those entries first, before its own action, under UP-SND-3's rules: a
  ``.part`` (regular file, not a link) directly in the real upload folder of the saved share folder.
"""

import json
import os
import secrets
import shutil
import stat
import time

from . import paths, store
from .errors import AddonError

OUTBOX_MAX_AGE = 60 * 60
WORKDIR_CHARS = 32
STALE_NAME = "stale-parts.json"
MAX_STALE = 100
MAX_STALE_BYTES = 256 * 1024
LINKED_TEXT = "The Sethlans outbox folder is a link; remove {root} and try again."


class ChildError(AddonError):
    """The background process could not be started or reached."""


def _real_dir(info):
    return stat.S_ISDIR(info.st_mode) and not paths.is_link(info)


def checked_outbox(folder, project_dir, create=False):
    """``<folder>/outbox`` when it is safe, ``None`` when it does not exist; ``StoreRefused`` or ``ChildError``."""
    if project_dir is None:
        store.check_folder(folder)
    else:
        paths.check_folder(folder, project_dir)
    root = paths.outbox(folder)
    if create:
        os.makedirs(root, mode=0o700, exist_ok=True)
    try:
        info = os.lstat(root)
    except FileNotFoundError:
        return None
    expected = os.path.join(os.path.realpath(folder), paths.OUTBOX_NAME)
    if not _real_dir(info) or os.path.normcase(os.path.realpath(root)) != os.path.normcase(expected):
        raise ChildError(LINKED_TEXT.format(root=root))
    return root


def clean_outbox(per_user_folder, now=None, max_age=OUTBOX_MAX_AGE, keep=None):
    """Remove work folders older than ``max_age`` seconds (not ``keep``, the one in use); the number removed."""
    try:
        root = checked_outbox(per_user_folder, None)
        entries = list(os.scandir(root)) if root else []
    except (AddonError, OSError):
        return 0
    now = time.time() if now is None else now
    removed = 0
    for entry in entries:
        name = entry.name
        if len(name) != WORKDIR_CHARS or any(ch not in "0123456789abcdef" for ch in name):
            continue
        if keep is not None and os.path.normcase(entry.path) == os.path.normcase(keep):
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if _real_dir(info) and now - info.st_mtime > max_age:
            shutil.rmtree(entry.path, ignore_errors=True)
            removed += 1
    return removed


def remove_part(path, share_folder, upload_folder):
    """Delete the ``.part`` at ``path`` if it passes UP-SND-3's rules; ``False`` when a retry later makes sense."""
    if not (isinstance(path, str) and path.endswith('.part') and isinstance(share_folder, str) and share_folder
            and isinstance(upload_folder, str) and upload_folder):
        return True
    try:
        base = os.path.normcase(os.path.realpath(os.path.join(share_folder, upload_folder)))
        if os.path.normcase(os.path.realpath(os.path.dirname(path))) != base:
            return True
        info = os.lstat(path)
        if stat.S_ISREG(info.st_mode) and not paths.is_link(info):
            os.unlink(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _stale_path(folder):
    return os.path.join(folder, STALE_NAME)


def _read_stale(folder):
    try:
        with open(_stale_path(folder), 'rb') as handle:
            raw = handle.read(MAX_STALE_BYTES + 1)
        data = json.loads(raw.decode('utf-8')) if len(raw) <= MAX_STALE_BYTES else []
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return []
    if not isinstance(data, list):
        return []
    keys = ('partial_path', 'share_folder', 'upload_folder')
    return [item for item in data if isinstance(item, dict) and all(isinstance(item.get(key), str) for key in keys)]


def _write_stale(folder, entries):
    path = _stale_path(folder)
    if not entries:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return
    tmp = os.path.join(folder, f".{STALE_NAME}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0), 0o600)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(json.dumps(entries[-MAX_STALE:]).encode('utf-8'))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def add_stale(per_user_folder, project_dir, partial_path, share_folder, upload_folder):
    """Remember a ``.part`` a forced stop left behind (local file only); the newest 100 are kept."""
    paths.check_folder(per_user_folder, project_dir)
    entries = _read_stale(per_user_folder)
    entries.append({'partial_path': partial_path, 'share_folder': share_folder, 'upload_folder': upload_folder})
    _write_stale(per_user_folder, entries)


def delete_stale(per_user_folder, project_dir, share_folder):
    """Delete the remembered ``.part`` files of ``share_folder`` (the caller found it reachable) that pass the
    rules; the number deleted.  Entries of other shares stay.  After the first ``OSError`` on this share the rest
    of its entries are not tried in this run and stay for the next one.  A refused folder does nothing."""
    try:
        paths.check_folder(per_user_folder, project_dir)
        entries = _read_stale(per_user_folder)
        mine = os.path.normcase(share_folder)
        kept, failed = [], False
        for item in entries:
            if os.path.normcase(item['share_folder']) != mine or failed:
                kept.append(item)
            elif not remove_part(item['partial_path'], item['share_folder'], item['upload_folder']):
                kept.append(item)
                failed = True
        if len(kept) != len(entries):
            _write_stale(per_user_folder, kept)
    except (AddonError, OSError):
        return 0
    return len(entries) - len(kept)
