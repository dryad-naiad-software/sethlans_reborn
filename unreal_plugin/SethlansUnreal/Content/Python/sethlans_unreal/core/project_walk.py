# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The files the project zip carries, and what stops it (UP-ZIP-1, UP-ZIP-2).

``walk(project_dir)`` is its own recursion over ``os.scandir`` (never ``os.walk``, which follows junctions):
every entry is classified with ``os.lstat`` before anything else, links and special files are refused and
not descended into, and the walk goes on to collect every finding.  It returns the regular files sorted by
archive name (no folder entries), the folders it skipped, and the lists the pre-flight notes show (UP-PF-N3).

Skipped (UP-ZIP-1): ``Saved``, ``Intermediate`` and ``DerivedDataCache`` at the project's top; ``Intermediate``
and ``Saved`` in each plugin folder (a folder holding a ``.uplugin``) under ``Plugins/``, a top-level ``Mods/``
and each folder of ``plugin_roots`` (the ``AdditionalPluginDirectories`` inside the project, relative; see
``paths.resolve_inside``); any folder holding ``SethlansUnreal.uplugin``; ``.git``, ``.svn``, ``.hg``, ``.vs``,
``.idea`` and ``.vscode`` at the top.  Other top-level names that start with ``.`` are zipped and listed
(``dot_top``); a ``.git``, ``.svn`` or ``.hg`` below the top is zipped and listed by path (``vcs_deep``).
Names are compared as the file system does (``os.path.normcase``).  The skip names are tested before the link
check: a skipped folder that is a link or junction (an artist's ``Saved`` on another drive) is listed as
skipped and never entered, not E1.  A link to a plugin folder holding ``SethlansUnreal.uplugin`` is not
entered either, but it is E1.

Findings (all errors, up to 200 items each): E1 links and special files, E2 names that break a rule, E3 case
duplicates and file-and-folder clashes, E4 more than 200,000 files, E5 over 256 GiB, E6 files that cannot be
opened (or folders that cannot be listed).  Standard library and the shared modules only.
"""

import dataclasses
import os
import stat

from . import paths, zip_names
from .errors import Cancelled
from .facts import ERROR, MAX_ITEMS, UPLUGIN_SUFFIX, finding, is_sethlans
from .zip_scan import DEFAULT_MAX_UNCOMPRESSED, MAX_ENTRIES

CANCEL_EVERY = 1000
TOP_SKIPPED = frozenset(os.path.normcase(name) for name in ('Saved', 'Intermediate', 'DerivedDataCache'))
TOP_VCS_IDE = frozenset(os.path.normcase(name) for name in ('.git', '.svn', '.hg', '.vs', '.idea', '.vscode'))
PLUGIN_SKIPPED = frozenset(os.path.normcase(name) for name in ('Intermediate', 'Saved'))
DEEP_VCS = frozenset(os.path.normcase(name) for name in ('.git', '.svn', '.hg'))
_OPEN_FLAGS = (os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
               | getattr(os, 'O_NONBLOCK', 0))
PLUGIN_ROOTS = ('Plugins', 'Mods')
BACKSLASH_TEXT = "a backslash in the name"

TEXTS = {
    'UP-ZIP-E1': "The project folder has links or special files the farm cannot take; replace them with real files:",
    'UP-ZIP-E2': "These names cannot be used on every worker; rename them:",
    'UP-ZIP-E3': "These names clash on Windows (same letters, or a file and a folder of one name); "
                 "rename one of each:",
    'UP-ZIP-E4': "The project has more than 200,000 files; the farm takes at most that many.",
    'UP-ZIP-E5': "The project is larger than the farm takes by default (256 GiB).",
    'UP-ZIP-E6': "These files cannot be read; close the programs that hold them:",
}


@dataclasses.dataclass(frozen=True)
class Entry:
    """One file of the zip: its path on disk, its name in the zip, its size and modification time."""

    path: str
    arcname: str
    size: int
    mtime_ns: int
    st_dev: int = 0
    st_ino: int = 0


@dataclasses.dataclass(frozen=True)
class Walk:
    entries: tuple
    skipped: tuple
    dot_top: tuple
    vcs_deep: tuple
    findings: tuple
    folder_name: str = ""  # the project folder's own name: the first part of every ``arcname``


class _Items:
    """The first 200 items of one finding code and the count beyond."""

    def __init__(self):
        self.items, self.more = [], 0

    def add(self, text):
        if len(self.items) < MAX_ITEMS:
            self.items.append(text)
        else:
            self.more += 1

    def finding(self, code):
        if not self.items:
            return None
        built = finding(ERROR, code, TEXTS[code], self.items)
        return dataclasses.replace(built, more=built.more + self.more)


def _reason(exc):
    return exc.strerror or type(exc).__name__


def _holds_plugin(names):
    """True when a folder lists a ``.uplugin``; ``SethlansUnreal.uplugin`` makes it ``(True, True)``."""
    plugin = ours = False
    for name in names:
        if name.endswith(UPLUGIN_SUFFIX):
            plugin = True
            ours = ours or is_sethlans(name[:-len(UPLUGIN_SUFFIX)])
    return plugin, ours


class _Walker:
    def __init__(self, project_dir, open_check, cancel, plugin_roots):
        self.roots = frozenset(os.path.normcase(root.strip('/')) for root in (*PLUGIN_ROOTS, *plugin_roots))
        self.project_dir = os.path.abspath(project_dir)
        self.folder_name = os.path.basename(self.project_dir)
        self.open_check, self.cancel = open_check, cancel
        self.entries, self.skipped, self.dot_top, self.vcs_deep = [], [], [], []
        self.links, self.names, self.unreadable = _Items(), _Items(), _Items()
        self.count = self.total = 0
        self.too_many = False

    def tick(self):
        self.count += 1
        if self.cancel is not None and self.count % CANCEL_EVERY == 0 and self.cancel.is_set():
            raise Cancelled()

    def run(self):
        stack = [(self.project_dir, '', '' in self.roots)]
        while stack and not self.too_many:
            stack.extend(self.folder(*stack.pop()))

    def folder(self, path, rel, in_plugins):
        """Scan one folder; returns the sub-folders to descend into as ``(path, rel, in_plugins)``."""
        try:
            with os.scandir(path) as listing:
                names = sorted(entry.name for entry in listing)
        except OSError as exc:
            self.unreadable.add(f"{rel or '.'}: {_reason(exc)}")
            return []
        plugin, ours = _holds_plugin(names)
        if ours and rel:
            self.skipped.append(rel)
            return []
        down = []
        for name in names:
            sub = self.entry(path, rel, name, in_plugins, plugin)
            if sub is not None:
                down.append(sub)
            if self.too_many:
                break
        return down

    def entry(self, path, rel, name, in_plugins, plugin):
        self.tick()
        child, child_rel = os.path.join(path, name), f"{rel}/{name}" if rel else name
        try:
            info = os.lstat(child)
        except OSError as exc:
            self.unreadable.add(f"{child_rel}: {_reason(exc)}")
            return None
        if (stat.S_ISDIR(info.st_mode) or paths.is_link(info)) and self.skips(child_rel, name, in_plugins, plugin):
            self.skipped.append(child_rel)
        elif paths.is_link(info):
            self.links.add(f"{child_rel}: a link")
        elif stat.S_ISDIR(info.st_mode):
            return self.subfolder(child, child_rel, name, in_plugins, plugin)
        elif not stat.S_ISREG(info.st_mode):
            self.links.add(f"{child_rel}: a special file")
        else:
            self.file(child, child_rel, name, info)
        return None

    @staticmethod
    def skips(child_rel, name, in_plugins, plugin):
        """UP-ZIP-1's skip names: at the project's top, or inside a plugin folder of a plugin root."""
        key = os.path.normcase(name)
        if '/' not in child_rel and key in TOP_SKIPPED | TOP_VCS_IDE:
            return True
        return in_plugins and plugin and key in PLUGIN_SKIPPED

    def subfolder(self, child, child_rel, name, in_plugins, plugin):
        key = os.path.normcase(name)
        top = '/' not in child_rel
        if top and key.startswith('.'):
            self.dot_top.append(child_rel)
        if not top and key in DEEP_VCS:
            self.vcs_deep.append(child_rel)
        if not self.name_ok(child_rel):
            return None
        return child, child_rel, in_plugins or os.path.normcase(child_rel) in self.roots

    def name_ok(self, rel):
        part = rel.rsplit('/', 1)[-1]
        problem = BACKSLASH_TEXT if '\\' in part else zip_names.component_problem(part)
        if problem:
            self.names.add(f"{rel}: {problem}")
        return problem is None

    def file(self, child, rel, name, info):
        if rel == name and name.startswith('.'):
            self.dot_top.append(rel)
        if not self.name_ok(rel):
            return
        if len(self.entries) >= MAX_ENTRIES:
            self.too_many = True
            return
        if self.open_check and not self.opens(child, rel):
            return
        self.total += info.st_size
        self.entries.append(Entry(child, f"{self.folder_name}/{rel}", info.st_size, info.st_mtime_ns,
                                  info.st_dev, info.st_ino))

    def opens(self, child, rel):
        try:
            fd = os.open(child, _OPEN_FLAGS)
        except OSError as exc:
            self.unreadable.add(f"{rel}: {_reason(exc)}")
            return False
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                self.links.add(f"{rel}: a special file")
                return False
        finally:
            os.close(fd)
        return True


def _clashes(entries):
    """E3's items: a file whose folded name is another file's, or a folder part of another file's name."""
    items, seen, prefixes = _Items(), {}, set()
    keys = [(entry.arcname.split('/', 1)[1], zip_names.fold_key(entry.arcname.split('/', 1)[1])) for entry in entries]
    for _rel, key in keys:
        prefixes.update(key[:depth] for depth in range(1, len(key)))
    for rel, key in keys:
        if key in seen:
            items.add(f"{rel}: same name as {seen[key]}, apart from letter case")
        elif key in prefixes:
            items.add(f"{rel}: also a folder")
        seen.setdefault(key, rel)
    return items


def walk(project_dir, *, plugin_roots=(), open_check=True, cancel=None):
    """Walk the project folder; ``Walk`` holds the files, the lists for the notes and the findings (UP-ZIP-2).

    ``plugin_roots`` are extra plugin folders inside the project, relative with ``/`` (``Plugins`` and ``Mods``
    always count)."""
    walker = _Walker(project_dir, open_check, cancel, plugin_roots)
    info = os.lstat(walker.project_dir)
    if paths.is_link(info) or not stat.S_ISDIR(info.st_mode):
        walker.links.add(f"{walker.folder_name}: a link or not a folder")
    else:
        walker.name_ok(walker.folder_name)  # it starts every name in the zip (a reserved name such as ``CON``)
        walker.run()
    entries = tuple(sorted(walker.entries, key=lambda entry: entry.arcname))
    found = [walker.links.finding('UP-ZIP-E1'), walker.names.finding('UP-ZIP-E2'),
             _clashes(entries).finding('UP-ZIP-E3')]
    if walker.too_many:
        found.append(finding(ERROR, 'UP-ZIP-E4', TEXTS['UP-ZIP-E4']))
    if walker.total > DEFAULT_MAX_UNCOMPRESSED:
        found.append(finding(ERROR, 'UP-ZIP-E5', TEXTS['UP-ZIP-E5']))
    found.append(walker.unreadable.finding('UP-ZIP-E6'))
    return Walk(entries, tuple(walker.skipped), tuple(walker.dot_top), tuple(walker.vcs_deep),
                tuple(item for item in found if item is not None), walker.folder_name)
