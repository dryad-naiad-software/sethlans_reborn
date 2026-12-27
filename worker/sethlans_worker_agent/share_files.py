# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How the archive and overlay code reaches a file of the share (UL-SH-1,
UL-SH-3, UL-SH-6).

``SharePath`` is a path below a share root, still as UNC text; ``str()`` is
that text, which is what records and messages keep. ``target(path)`` says how
it is opened on this computer:

* where UNC paths open as they are (Windows): the UNC text itself, used with
  ``os.stat`` and ``open`` as before;
* elsewhere: the ``SharePath``, which ``share_posix`` finds in the local
  folder. Nothing is looked up until a probe or stream thread does it.

``probe`` and ``check_root`` are the reachability checks. ``ShareFile`` is one
opened file: found and opened once in a stream thread, then checked, copied
and hashed from that one descriptor. ``close_aside`` never closes on the
calling thread, because closing a file on a dead mount can block.
``ShareTree`` is an overlay folder: walked by its real path, its files opened
from the folder's descriptor.

``prove_folder`` is called for a file that had its pinned checksum when it was
read from the folder; ``folder_proven`` then holds until the worker restarts.

``error_text`` is the text of an ``OSError`` for a message that may leave
this computer: with a local folder it holds the error and the name relative
to the share, never the path.
"""
import contextlib
import logging
import os
import stat
import threading
from dataclasses import dataclass
from typing import Callable, Tuple, Union

from sethlans_worker_agent import share_folder, share_posix
from sethlans_worker_agent.project_archive.errors import ShareUnavailableError
from sethlans_worker_agent.share_posix import ShareNameError
from shared.unreal.unc import UncPath, validate_unc_dir, validate_unc_path

logger = logging.getLogger(__name__)

_MAX_LOGGED = 256
_logged = set()                 # refused names already in the log
_logged_lock = threading.Lock()  # leaf lock
_proven = threading.Event()      # a file read from the local folder had its pinned checksum


@dataclass(frozen=True)
class SharePath:
    root: UncPath
    path: UncPath

    def __str__(self) -> str:
        return self.path.canonical

    @property
    def names(self) -> Tuple[str, ...]:
        return self.path.rest[len(self.root.rest):]

    @property
    def relative(self) -> str:
        return '/'.join(self.names) or 'the share'


Target = Union[str, SharePath]


def share_of(path: UncPath) -> UncPath:
    """``\\\\host\\share`` of a path."""
    return validate_unc_dir(f'\\\\{path.host}\\{path.share}')


def target(path) -> Target:
    """How the validated share path is opened here; ``ValueError`` when it is no UNC path below a share.

    Without UNC paths only a ``SharePath`` will do: a plain text does not say where its share root ends.
    """
    checked = validate_unc_path(str(path))
    if share_folder.native_unc():
        return share_folder.folder_of(checked)
    if not isinstance(path, SharePath):
        raise ValueError("the share root of the path is not known")
    return SharePath(path.root, checked)


def probe_targets(root: UncPath, path: UncPath) -> Tuple[Target, Target]:
    """What the host probe and the path probe look at: ``\\\\host\\share`` on Windows, else the root's folder."""
    if share_folder.native_unc():
        return share_folder.folder_of(share_of(path)), share_folder.folder_of(path)
    return SharePath(root, root), SharePath(root, path)


def error_text(exc: OSError, name: str = '') -> str:
    if share_folder.native_unc():
        return str(exc)
    text = exc.strerror or type(exc).__name__
    return f"{text}: {name}" if name else text


def check_root(root: UncPath, stat_fn: Callable = os.stat) -> Tuple[bool, str]:
    """``(reachable, reason)`` of the share root. Touches the share."""
    if share_folder.native_unc():
        st = stat_fn(share_folder.folder_of(root))
        return (True, '') if stat.S_ISDIR(st.st_mode) else (False, 'not a directory')
    try:
        share_posix.check_root(root)
    except share_folder.ShareFolderError as exc:
        return False, str(exc)
    except OSError as exc:
        return False, f"{type(exc).__name__}: {error_text(exc)}"
    return True, ''


def _log_refusal(relative: str, exc: ShareNameError) -> None:
    line = f"The path '{relative}' on the Sethlans share {exc}"
    with _logged_lock:
        if line in _logged or len(_logged) >= _MAX_LOGGED:
            return
        _logged.add(line)
    logger.warning("%s", line)


def probe(share_path: SharePath, kind: str) -> bool:
    """True when the path is there as a regular file (``'file'``) or a plain folder (``'dir'``). Touches the share."""
    if not share_path.names:
        return check_root(share_path.root)[0]
    try:
        with share_posix.open_root(share_path.root) as (_fd, real):
            mode = os.lstat(share_posix.find(real, share_path.names, last_link=kind == 'file')).st_mode
    except ShareNameError as exc:
        _log_refusal(share_path.relative, exc)
        return False
    except share_folder.ShareFolderError:
        return False  # the share check logs why
    return stat.S_ISREG(mode) if kind == 'file' else stat.S_ISDIR(mode)


class ShareFile:
    """One file of the share behind a local folder, opened once.

    ``examine`` opens it (stream thread), ``take`` hands the reader to the
    thread that copies and closes it, ``again`` reads the same descriptor's
    state after the copy. ``close_aside`` gives up a reader nobody took; an
    ``examine`` that ends later closes its own.
    """

    def __init__(self, share_path: SharePath):
        self._path = share_path
        self._lock = threading.Lock()  # leaf lock
        self._reader = None
        self._fd = -1
        self._given_up = False

    def examine(self) -> os.stat_result:
        reader = None
        try:
            with share_posix.open_root(self._path.root) as (root_fd, real):
                found = share_posix.find(real, self._path.names)
                reader = share_posix.open_file(root_fd, share_posix.parts_below(real, found))
            st = os.fstat(reader.fileno())
        except BaseException as exc:
            if reader is not None:
                with contextlib.suppress(OSError):  # a dying mount: the first error is the one to report
                    reader.close()
            if isinstance(exc, OSError):
                raise ShareUnavailableError("the archive on the share cannot be read: "
                                            f"{error_text(exc, self._path.relative)}") from exc
            raise
        with self._lock:
            given_up = self._given_up
            if not given_up:
                self._reader, self._fd = reader, reader.fileno()
        if given_up:
            reader.close()
        return st

    def take(self):
        with self._lock:
            reader, self._reader = self._reader, None
        if reader is None:
            raise ShareUnavailableError("the archive on the share is no longer open")
        return reader

    def again(self) -> os.stat_result:
        try:
            return os.fstat(self._fd)
        except OSError as exc:
            raise ShareUnavailableError("the archive on the share cannot be read: "
                                        f"{error_text(exc, self._path.relative)}") from exc

    def close_aside(self) -> None:
        with self._lock:
            self._given_up = True
            reader, self._reader = self._reader, None
        if reader is not None:
            threading.Thread(target=reader.close, name='unreal-share-close', daemon=True).start()


class ShareTree:
    """An overlay folder of the share behind a local folder; every method runs in a stream thread."""

    def __init__(self, share_path: SharePath):
        self._path = share_path
        self._parts: Tuple[str, ...] = ()

    def find(self) -> str:
        """The real path of the folder (itself no link), for the walk."""
        with share_posix.open_root(self._path.root) as (_fd, real):
            found = share_posix.find(real, self._path.names, last_link=False)
            self._parts = share_posix.parts_below(real, found)
            return found

    def open(self) -> int:
        """A descriptor of the folder ``find`` found; the caller closes it."""
        with share_posix.open_root(self._path.root) as (root_fd, _real):
            return share_posix.open_folder(root_fd, self._parts)

    @staticmethod
    def open_file(folder_fd: int, relpath: str):
        """A file below the opened folder, no link followed."""
        return share_posix.open_file(folder_fd, relpath.split('/'))


def prove_folder(source) -> None:
    """``source`` had its pinned checksum; it proves the folder when it was read from there."""
    if isinstance(source, (ShareFile, ShareTree)):
        _proven.set()


def folder_proven() -> bool:
    """True once a file read from the local folder had its pinned checksum (a cached archive proves nothing)."""
    return _proven.is_set()


def reset_for_tests() -> None:
    _proven.clear()
    with _logged_lock:
        _logged.clear()
