# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Checking a zip the artist picked on the share (UP-ZIP-5), in the child.

``check(zip_path, share_folder, open_stem, jobs, ...)`` opens the file once, without following a link,
and reads it with the ``zip_scan`` mirror of the worker's pre-check and pre-scan (E7).  Then:

- exactly one ``*.uproject`` at depth 1 to 3 that passes ``validate_uproject_relpath`` (E8);
- UP-PF-W7 when its stem differs from the open project's;
- every ticked job's ``/Game/...`` map, sequence and preset package is in the zip as
  ``<root>/Content/<path>.umap``, ``.uasset``, ``.utxtmap`` or ``.utxt`` (E9); the names are compared with ``fold_key``, as the
  farm compares them, since case can differ on Windows.  Paths outside ``/Game`` are not checked;
- UP-PF-N2, the note with the zip's modification time.

The real path of the zip must lie inside the share folder (UP-PF-E11 otherwise; the pre-flight's check
is lexical).  With ``hash_file`` (in ``send``) the whole file is hashed from the same open handle, when
nothing is wrong.  The share is only read.  Standard library and the shared modules only.
"""

import hashlib
import os
import stat
import time
import zipfile
from dataclasses import dataclass

from . import paths, zip_names
from .errors import Cancelled
from .facts import ERROR, NOTE, WARNING, finding
from .rules import validate_uproject_relpath
from .zip_scan import DEFAULT_MAX_UNCOMPRESSED, REFUSED_TEXT, ZipRefused, precheck, scan

CHUNK_SIZE = 1024 * 1024
PROGRESS_EVERY = 8 * 1024 * 1024
GAME_PREFIX = "/Game/"
UPROJECT_SUFFIX = ".uproject"
TEXTS = {
    'UP-PF-E11': "Pick a zip inside the share folder {folder}.",
    'UP-ZIP-E8': "The zip must hold exactly one .uproject at depth 1 to 3; it has:",
    'UP-ZIP-E9': "The zip has no {path}; it may be older than the project.",
    'UP-PF-W7': "The zip holds project {zip}, not the open project {open}.",
    'UP-PF-N2': "The farm gets {zip}, last changed {date}. Changes saved since then are not in it.",
}
PACKAGE_EXTENSIONS = ('.umap', '.uasset', '.utxtmap', '.utxt')  # binary and text assets
_OPEN_FLAGS = (os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
               | getattr(os, 'O_NONBLOCK', 0))


@dataclass(frozen=True)
class Checked:
    uproject_path: str
    root: str
    sha256: str
    findings: tuple


class _Outside(Exception):
    """The zip is not the file inside the share folder that was checked."""


def _real_inside(zip_path, share_folder):
    """The real path of the zip when it is below the real path of the share folder, else ``None``."""
    zip_real = os.path.realpath(zip_path)
    share_real = os.path.realpath(share_folder)
    try:
        inside = os.path.normcase(zip_real) != os.path.normcase(share_real) and os.path.commonpath(
            [os.path.normcase(zip_real), os.path.normcase(share_real)]) == os.path.normcase(share_real)
    except ValueError:  # another drive
        return None
    return zip_real if inside else None


def _open(zip_path, real):
    """The zip opened once for reading, as ``(handle, fstat)``.

    Anything but a regular file is refused from the ``lstat``, before the open (a FIFO would block it); the open
    does not follow a link and does not block; the opened file must be the file at the real path that was checked
    inside the share (``_Outside`` otherwise)."""
    before = os.lstat(zip_path)
    if paths.is_link(before):
        raise ZipRefused("the file is a link")
    if not stat.S_ISREG(before.st_mode):
        raise ZipRefused("the file is not a regular file")
    fd = os.open(zip_path, _OPEN_FLAGS)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ZipRefused("the file is not a regular file")
        if not os.path.samestat(info, os.stat(real)):
            raise _Outside()
        return os.fdopen(fd, 'rb'), info
    except BaseException:
        os.close(fd)
        raise


def _read(handle, size):
    """The scan of the zip (``precheck`` first, then ``ZipFile``); raises ``ZipRefused`` or what ``zipfile`` raises."""
    precheck(handle, size)
    handle.seek(0)
    with zipfile.ZipFile(handle) as zf:
        return scan(zf, DEFAULT_MAX_UNCOMPRESSED)


def _refused(exc):
    """E7: the zip breaks a farm rule; only a ``ZipRefused`` carries its own reason (no OS text, no local path)."""
    if isinstance(exc, ZipRefused):
        reason = str(exc)
    else:
        reason = "the file cannot be read" if isinstance(exc, OSError) else "unreadable zip"
    return Checked('', '', '', (finding(ERROR, 'UP-ZIP-E7', REFUSED_TEXT.format(reason=reason)),))


def _uproject(relpaths):
    """``(path, finding)``: the one usable ``.uproject`` at depth 1 to 3, or E8 naming what the zip has."""
    good, bad = [], []
    for rel in relpaths:
        if len(rel.split('/')) <= 3 and rel.lower().endswith(UPROJECT_SUFFIX):
            try:
                good.append(validate_uproject_relpath(rel))
            except ValueError as exc:
                bad.append(f"{rel}: {exc}")
    if len(good) == 1:
        return good[0], None
    return '', finding(ERROR, 'UP-ZIP-E8', TEXTS['UP-ZIP-E8'], good + bad)


def _packages(jobs):
    """The ``/Game/...`` package paths of the jobs' map, sequence and preset, once each, in order."""
    found = {}
    for job in jobs:
        for path in (job.map_path, job.sequence_path, job.preset_path):
            if isinstance(path, str) and path.startswith(GAME_PREFIX):
                found.setdefault(path.split('.', 1)[0], None)
    return list(found)


def _missing(relpaths, root, jobs):
    """One E9 finding per package the zip does not hold (as ``.umap``, ``.uasset``, ``.utxtmap`` or ``.utxt``,
    compared by ``fold_key``)."""
    held = {zip_names.fold_key(rel) for rel in relpaths}
    base = f"{root}/Content/" if root else "Content/"
    out = []
    for package in _packages(jobs):
        stem = base + package[len(GAME_PREFIX):]
        if not any(zip_names.fold_key(stem + ext) in held for ext in PACKAGE_EXTENSIONS):
            out.append(finding(ERROR, 'UP-ZIP-E9', TEXTS['UP-ZIP-E9'].format(path=package)))
    return out


def _hash(handle, size, cancel, progress):
    handle.seek(0)
    digest, done, reported = hashlib.sha256(), 0, 0
    while True:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        chunk = handle.read(CHUNK_SIZE)
        if not chunk:
            return digest.hexdigest()
        digest.update(chunk)
        done += len(chunk)
        if progress is not None and done - reported >= PROGRESS_EVERY:
            reported = done
            progress(done, size)


def _verdicts(relpaths, open_stem, jobs, zip_path, info):
    """``(uproject_path, root, findings)`` for a zip the farm takes."""
    uproject, bad = _uproject(relpaths)
    if bad is not None:
        return '', '', [bad]
    root = uproject.rpartition('/')[0]
    found = _missing(relpaths, root, jobs)
    stem = uproject.rpartition('/')[2][:-len(UPROJECT_SUFFIX)]
    if stem != open_stem:
        found.append(finding(WARNING, 'UP-PF-W7', TEXTS['UP-PF-W7'].format(zip=stem, open=open_stem)))
    date = time.strftime('%Y-%m-%d %H:%M', time.localtime(info.st_mtime))
    found.append(finding(NOTE, 'UP-PF-N2', TEXTS['UP-PF-N2'].format(zip=os.path.basename(zip_path), date=date)))
    return uproject, root, found


def check(zip_path, share_folder, open_stem, jobs, *, hash_file=False, cancel=None, progress=None):
    """Check the existing zip ``zip_path`` for the ticked ``jobs`` of the project ``open_stem``; ``Checked``."""
    outside = Checked('', '', '', (finding(ERROR, 'UP-PF-E11', TEXTS['UP-PF-E11'].format(folder=share_folder)),))
    real = _real_inside(zip_path, share_folder)
    if real is None:
        return outside
    try:
        handle, info = _open(zip_path, real)
    except _Outside:
        return outside
    except (OSError, ZipRefused) as exc:
        return _refused(exc)
    with handle:
        try:
            scanned = _read(handle, info.st_size)
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, EOFError) as exc:  # ZipRefused too
            return _refused(exc)
        uproject, root, found = _verdicts(scanned.file_relpaths, open_stem, jobs, zip_path, info)
        failed = any(item.level == ERROR for item in found)
        digest = _hash(handle, info.st_size, cancel, progress) if hash_file and not failed else ''
    return Checked(uproject, root, digest, tuple(found))
