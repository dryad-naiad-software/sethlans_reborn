# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reading files of the engine and of a project by their Unreal path (#755).

Unreal ignores the case of names on every system (on Linux it looks for the
file that differs only in case), so ``FileTree`` takes the exact name first
and then the first one that differs only in case.

A project is untrusted. What its own content causes raises
``ProjectFileProblem`` with a plain text: a link on the way, a special file,
text that is no text, a file that is too large, or more configuration than
one check reads (``MAX_TOTAL_BYTES``, ``MAX_FILES``). A read that fails is an
``OSError`` in both trees: this computer's fault, not the project's.
"""
import os
import stat
from typing import Dict, List, NamedTuple, Optional, Set

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor.windows_values.wording import say
from sethlans_worker_agent.unreal_executor.zen_guard import decode_ini

MAX_FILE_BYTES = 4 * 1024 * 1024     # the engine's largest ini file has about 0.2 MB
MAX_TOTAL_BYTES = 16 * 1024 * 1024   # of one project, over all files of one check
MAX_FILES = 3000
TOO_MUCH = "This project has too much configuration to check."

_OPEN_FLAGS = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NONBLOCK', 0)
_NO_LINK = getattr(os, 'O_NOFOLLOW', 0)


class ProjectFileProblem(Exception):
    """A project file that cannot be judged; ``message`` is for people and names the file."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class _Listing(NamedTuple):
    names: Dict[str, None]     # as spelled, sorted
    folded: Dict[str, str]     # lower case -> the first name spelled so


class FileTree:

    def __init__(self, root, trusted: bool = False):
        self.root, self.trusted = os.fspath(root), trusted
        self._listings: Dict[str, _Listing] = {}
        self._texts: Dict[str, Optional[str]] = {}
        self._modes: Dict[str, int] = {}
        self._walked: Set[str] = set()
        self._bytes = self._files = 0

    def path(self, rel: str) -> str:
        return os.path.join(self.root, *rel.split('/')) if rel else self.root

    def refuse(self, rel: str, why: str) -> Exception:
        """The error for a file whose content cannot be used: the engine's is this computer's fault."""
        return OSError(say("Unreal Engine file {rel} ", rel=rel) + why) if self.trusted else \
            ProjectFileProblem(say("Project file {rel} ", rel=rel) + why)

    def _failed(self, rel: str, exc: OSError) -> OSError:
        """A failed read, naming the file but not the folder it is in."""
        owner = "Unreal Engine" if self.trusted else "Project"
        return OSError(say("{owner} file {rel} cannot be read ({kind}).", owner=owner, rel=rel, kind=type(exc).__name__))

    def _listing(self, rel_dir: str) -> _Listing:
        """The names in an existing folder (its real spelling); empty for a file."""
        if rel_dir not in self._listings:
            try:
                names = sorted(os.listdir(fs_safe.long_path(self.path(rel_dir))))
            except NotADirectoryError:
                names = []
            except OSError as exc:
                raise self._failed(rel_dir, exc) from exc
            folded: Dict[str, str] = {}
            for name in names:
                folded.setdefault(name.lower(), name)
            self._listings[rel_dir] = _Listing(dict.fromkeys(names), folded)
        return self._listings[rel_dir]

    def _mode(self, rel: str) -> int:
        if rel not in self._modes:
            path = fs_safe.long_path(self.path(rel))
            try:
                found = os.stat(path) if self.trusted else os.lstat(path)
            except OSError as exc:
                raise self._failed(rel, exc) from exc
            if not self.trusted and fs_safe.is_reparse(found):
                raise self.refuse(rel, "is a link; projects with links are not rendered.")
            self._modes[rel] = found.st_mode
        return self._modes[rel]

    def find(self, rel: str) -> Optional[str]:
        """The real spelling of ``rel`` in this tree, or ``None`` when there is no such file or folder."""
        real = ''
        for part in rel.split('/'):
            listing = self._listing(real)
            name = part if part in listing.names else listing.folded.get(part.lower())
            if name is None:
                return None
            real = f'{real}/{name}' if real else name
            self._mode(real)
        return real

    def is_dir(self, rel: str) -> bool:
        return stat.S_ISDIR(self._mode(rel))

    def files(self, rel_dir: str, suffix: str) -> List[str]:
        """The real paths of the files with ``suffix`` directly in ``rel_dir``."""
        real = self.find(rel_dir)
        if real is None:
            return []
        return [f'{real}/{name}' for name in self._listing(real).names
                if name.lower().endswith(suffix) and not self.is_dir(f'{real}/{name}')]

    def text(self, rel: str) -> Optional[str]:
        """The decoded text of a file, or ``None`` when there is none."""
        if rel not in self._texts:
            real = self.find(rel)
            self._texts[rel] = None if real is None else self._read(real)
        return self._texts[rel]

    def _bytes_of(self, rel: str) -> bytes:
        """At most one byte more than allowed. A pipe or link put there since the look cannot block or lead away."""
        try:
            handle = os.open(fs_safe.long_path(self.path(rel)), _OPEN_FLAGS | (0 if self.trusted else _NO_LINK))
            with os.fdopen(handle, 'rb') as file:
                if stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    return file.read(MAX_FILE_BYTES + 1)
        except OSError as exc:
            raise self._failed(rel, exc) from exc
        raise self.refuse(rel, "is not a regular file.")

    def _read(self, rel: str) -> str:
        if not stat.S_ISREG(self._mode(rel)):
            raise self.refuse(rel, "is not a regular file.")
        data = self._bytes_of(rel)
        if len(data) > MAX_FILE_BYTES:
            raise self.refuse(rel, "is too large to check.")
        self._bytes, self._files = self._bytes + len(data), self._files + 1
        if not self.trusted and (self._bytes > MAX_TOTAL_BYTES or self._files > MAX_FILES):
            raise ProjectFileProblem(TOO_MUCH)
        try:
            return decode_ini(data)
        except UnicodeDecodeError as exc:
            raise self.refuse(rel, "is not a valid UTF-8 or UTF-16 text file.") from exc

    def plugin_files(self, rel_dir: str) -> List[str]:
        """Every ``.uplugin`` under ``rel_dir``; as Unreal does, not below a folder that already has one.

        No folder is looked at twice in one check: an earlier call has what is below it."""
        start = self.find(rel_dir)
        found, pending = [], [start] if start is not None and self.is_dir(start) else []
        while pending:
            folder = pending.pop()
            if folder in self._walked:
                continue
            self._walked.add(folder)
            children = [f'{folder}/{name}' for name in self._listing(folder).names]
            own = [child for child in children if child.lower().endswith('.uplugin') and not self.is_dir(child)]
            if own:
                found.append(own[0])
            else:
                pending.extend(child for child in children if self.is_dir(child))
        return sorted(found)
