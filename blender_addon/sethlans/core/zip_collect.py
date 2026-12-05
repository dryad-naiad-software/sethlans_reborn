# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Collecting the files of the project folder's zip (BA-ZIP-2, BA-ZIP-3).

``Collector`` gathers ``ZipEntry`` values for ``zip_package.select``:

- ``add_leftover(path, kind, sequence, tree)``: one leftover of the
  packing child, its path already normalized.  A cache folder (``tree``)
  brings its whole tree; any other folder is listed as not a regular file.
  A sequence or tile name brings the files of its folder that match it
  (``name_pattern``); anything else the file itself.
- Links are never followed: a link or other reparse point on the way from
  the project folder to the file, or inside a cache folder, is listed with
  the reason ``link`` (``is_link``).
- Each entry keeps the file's identity (``st_dev``, ``st_ino``), which the
  writer checks again on the opened file; a file that is the add-on's
  connection file (a hard link to it, say) is refused.
- Each name in the zip is checked with the manager's rules
  (``zip_names``) and against the names already taken, case-insensitively;
  a file that breaks one is listed with the reason instead.
- Files, files left out and folders searched count toward the 200,000
  entries; 64 GiB of files stop the send too (``AddonError``).  Cancel is
  checked for every one.

A matched sequence file keeps the scene's spelling of the name with the
disk's digits, so a farm machine that tells letter case apart finds it.
"""

import dataclasses
import os
import re
import stat
import sys

from . import zip_names
from .errors import AddonError, Cancelled
from .facts import FileItem
from .paths import names_folder, path_key

MAX_ENTRIES = 200_000
MAX_BYTES = 64 * 1024 ** 3
LINK_REASON = "link"
MISSING_REASON = "missing"
SPECIAL_REASON = "not a regular file"
UNREADABLE_REASON = "could not be read"
USER_FOLDER_REASON = "inside the add-on's user folder"
TOKEN_FILE_REASON = "the add-on's connection file"
WHOLE_FOLDER_REASON = "names the whole project folder"
DUPLICATE_REASON = "same name as another file in the zip, apart from letter case"
FILE_AND_FOLDER_REASON = "a file and a folder with the same name"
TOO_MANY_TEXT = ("The zip of the project folder would take more than 200,000 files and folders; "
                 "the manager takes up to 200,000.")
TOO_LARGE_TEXT = "The files to zip from the project folder are over 64 GiB; the manager takes up to 64 GiB."
SEQ_IMAGE, SEQ_FRAME = "image", "frame"
# Blender's movie extensions (imb_ext_movie, the same in 4.2, 5.0 and 5.3): a movie is one file, never a sequence.
MOVIE_EXTENSIONS = frozenset({
    '.avi', '.flc', '.mov', '.movie', '.mp4', '.m4v', '.m2v', '.m2t', '.m2ts', '.mts', '.ts', '.mv', '.avs', '.wmv',
    '.ogv', '.ogg', '.r3d', '.dv', '.mpeg', '.mpg', '.mpg2', '.vob', '.mkv', '.flv', '.divx', '.xvid', '.mxf',
    '.webm', '.gif',
})
_TOKENS = re.compile(r'(<UDIM>|<UVTILE>)')
_TOKEN_SLOTS = {'<UDIM>': '[0-9]{4}', '<UVTILE>': 'u[0-9]+_v[0-9]+'}
_LAST_DIGITS = re.compile(r'[0-9]+(?=[^0-9]*$)')
_END_DIGITS = re.compile(r'[0-9]+$')
# Windows and macOS file systems ignore letter case by default, and so does Blender's lookup there.
_CASE_FLAGS = re.IGNORECASE if sys.platform in ('win32', 'darwin') else 0


@dataclasses.dataclass(frozen=True)
class ZipEntry:
    """One file of the zip: its path on disk, its name in the zip, its size and identity (``st_dev``, ``st_ino``)."""

    source: str
    arcname: str
    size: int
    identity: tuple = ()


_NAME_SURROGATE = 0x20000000  # Microsoft's IsReparseTagNameSurrogate bit: set on symlinks, junctions, other link tags


def is_link(info):
    """``True`` for a symbolic link, a junction or another link-type reparse point (``os.lstat`` result).

    A cloud placeholder (OneDrive files on demand) is a reparse point without the name-surrogate bit: not a link.
    """
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_reparse_tag', 0) & _NAME_SURROGATE)


def identity(info):
    """``(st_dev, st_ino)``, or ``()`` where the file system gives no inode number."""
    return (info.st_dev, info.st_ino) if info.st_ino else ()


def _lstat(path):
    try:
        return os.lstat(path)
    except (OSError, ValueError):
        return None


def name_pattern(name, sequence):
    """``(regex, literal parts)`` for the files a sequence or tile name stands for, or ``None`` for one file.

    Tokens always match.  ``sequence`` ``"image"`` matches the last digit
    run, ``"frame"`` a digit run right before the extension; ``""`` and a
    movie extension give one file.
    """
    if _TOKENS.search(name):
        parts = _TOKENS.split(name)
        regex = ''.join(f"({_TOKEN_SLOTS[p]})" if i % 2 else re.escape(p) for i, p in enumerate(parts))
        return re.compile(regex, _CASE_FLAGS), parts[0::2]
    stem, dot, ext = name.rpartition('.')
    stem, ext = (stem, dot + ext) if dot else (name, '')
    if sequence not in (SEQ_IMAGE, SEQ_FRAME) or ext.lower() in MOVIE_EXTENSIONS:
        return None
    match = (_END_DIGITS if sequence == SEQ_FRAME else _LAST_DIGITS).search(stem)
    if match is None:
        return None
    before, after = stem[:match.start()], stem[match.end():] + ext
    return re.compile(re.escape(before) + '([0-9]+)' + re.escape(after), _CASE_FLAGS), [before, after]


def _spelled(literals, match):
    """The scene's spelling of a matched name: its literal parts with the disk's digits."""
    out = [literals[0]]
    for index, literal in enumerate(literals[1:], start=1):
        out += [match.group(index), literal]
    return ''.join(out)


class Collector:
    """The zip's files and the files left out, for one project folder."""

    def __init__(self, folder, user_folder, packed_size, cancel_event, forbidden=frozenset()):
        self.folder = folder
        self.user_folder = user_folder
        self.cancel_event = cancel_event
        self.forbidden = forbidden
        self.entries, self.skipped = [], []
        self.total = packed_size
        self._files, self._dirs, self._seen = set(), set(), set()
        self._listings = {}
        self._count = 1  # the packed copy

    def tick(self):
        """One more file, file left out or folder searched: Cancel, then the entry limit."""
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise Cancelled()
        self._count += 1
        if self._count > MAX_ENTRIES:
            raise AddonError(TOO_MANY_TEXT)

    def skip(self, path, kind, reason):
        self.tick()
        self.skipped.append(FileItem(path, kind, reason))

    def relname(self, path):
        return os.path.relpath(path, self.folder).replace(os.sep, '/')

    def claim(self, arcname):
        """Reserve a name (the packed copy's first); the reason it cannot be used, or ``None``."""
        problem = zip_names.name_problem(arcname)
        if problem:
            return problem
        key = zip_names.fold_key(arcname)
        if key in self._files:
            return DUPLICATE_REASON
        if key in self._dirs or any(key[:depth] in self._files for depth in range(1, len(key))):
            return FILE_AND_FOLDER_REASON
        self._files.add(key)
        self._dirs.update(key[:depth] for depth in range(1, len(key)))
        return None

    def _refusal(self, info, arcname):
        if not stat.S_ISREG(info.st_mode):
            return SPECIAL_REASON
        if identity(info) and identity(info) in self.forbidden:
            return TOKEN_FILE_REASON
        return self.claim(arcname)

    def add_file(self, path, kind, info, arcname=None):
        key = path_key(path)
        if key in self._seen:
            return
        self._seen.add(key)
        arcname = arcname or self.relname(path)
        problem = self._refusal(info, arcname)
        if problem:
            self.skip(path, kind, problem)
            return
        self.tick()
        self.entries.append(ZipEntry(path, arcname, info.st_size, identity(info)))
        self.total += info.st_size
        if self.total > MAX_BYTES:
            raise AddonError(TOO_LARGE_TEXT)

    def link_on_the_way(self, path):
        """``True`` when the path, or a folder between the project folder and it, is a link."""
        current = self.folder
        for part in os.path.relpath(path, self.folder).split(os.sep):
            current = os.path.join(current, part)
            info = _lstat(current)
            if info is None:
                return False
            if is_link(info):
                return True
        return False

    def _listing(self, folder):
        """The sorted names in ``folder`` (read once per folder), or ``None`` when it cannot be read."""
        if folder not in self._listings:
            try:
                with os.scandir(folder) as found:
                    self._listings[folder] = sorted(entry.name for entry in found)
            except OSError:
                self._listings[folder] = None
        return self._listings[folder]

    def _tree_entry(self, path, kind, folders):
        info = _lstat(path)
        if info is None or is_link(info):
            self.skip(path, kind, LINK_REASON if info else UNREADABLE_REASON)
        elif stat.S_ISDIR(info.st_mode):
            folders.append(path)
        else:
            self.add_file(path, kind, info)

    def add_tree(self, top, kind):
        """Every regular file under ``top``; links and special files are listed, never followed."""
        stack = [top]
        while stack:
            current = stack.pop()
            self.tick()
            if self.user_folder and names_folder(current, self.user_folder):
                self.skip(current, kind, USER_FOLDER_REASON)
                continue
            names = self._listing(current)
            if names is None:
                self.skip(current, kind, UNREADABLE_REASON)
                continue
            folders = []
            for name in names:
                self._tree_entry(os.path.join(current, name), kind, folders)
            stack.extend(reversed(folders))

    def add_matches(self, path, kind, sequence):
        """The files a sequence or tile name stands for; ``False`` when the name is a single file."""
        directory, name = os.path.split(path)
        slots = name_pattern(name, sequence)
        if slots is None:
            return False
        regex, literals = slots
        prefix = self.relname(directory)
        prefix = '' if prefix == '.' else prefix + '/'
        matched = False
        for disk_name in self._listing(directory) or ():
            match = regex.fullmatch(disk_name)
            if match is None:
                continue
            matched = True
            source = os.path.join(directory, disk_name)
            info = _lstat(source)
            if info is None or is_link(info):
                self.skip(source, kind, LINK_REASON if info else UNREADABLE_REASON)
            else:
                self.add_file(source, kind, info, prefix + _spelled(literals, match))
        return matched

    def _add_folder(self, path, kind, tree):
        if path_key(path) == path_key(self.folder):
            self.skip(path, kind, WHOLE_FOLDER_REASON)
        elif not tree:
            self.skip(path, kind, SPECIAL_REASON)
        else:
            self.add_tree(path, kind)

    def add_leftover(self, path, kind, sequence='', tree=False):
        """One normalized leftover path inside the project folder."""
        if self.link_on_the_way(path):
            self.skip(path, kind, LINK_REASON)
            return
        if self.user_folder and names_folder(path, self.user_folder):
            self.skip(path, kind, USER_FOLDER_REASON)
            return
        info = _lstat(path)
        if info is not None and stat.S_ISDIR(info.st_mode):
            self._add_folder(path, kind, tree)
        elif self.add_matches(path, kind, sequence):
            return
        elif info is None:
            self.skip(path, kind, MISSING_REASON)
        else:
            self.add_file(path, kind, info)
