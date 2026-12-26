# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The plain values the editor glue hands to the pre-flight (UP-PF-1).

- ``JobFacts``: one job of the editor's Movie Render Queue.
- ``UprojectFacts``: what the ``.uproject`` says (``read_uproject``).
- ``EditorFacts``: the editor, the project and its jobs; the glue fills it
  on the game thread, tests build it by hand.
- ``SendPlan``: the dialog's choices.
- ``Finding``: one pre-flight result (``level``, ``code``, ``text``, up to
  200 ``items`` and the count beyond in ``more``).

Everything is immutable, so the child can read it while the editor goes on.
Nothing here imports ``unreal``.
"""

import dataclasses
import itertools
import json
import os
import re
import stat

from . import paths
from .errors import clean_text

ERROR = 'error'
WARNING = 'warning'
NOTE = 'note'
MAX_ITEMS = 200
TEXT_CHARS = 1000
ITEM_CHARS = 1024
MAX_UPROJECT_BYTES = 1024 * 1024
PLUGIN_NAME = "SethlansUnreal"
UPLUGIN_SUFFIX = ".uplugin"
CONFIG_MODES = ("graph", "preset", "basic")
SUBGRAPHS = "subgraphs"
GRAPH_PROBLEMS = ("", SUBGRAPHS, "Branch", "Select", "Branch, Select")
MAX_PLUGIN_ENTRIES = 10000
SKIPPED_FOLDER = "content"


@dataclasses.dataclass(frozen=True)
class Finding:
    """One pre-flight result; ``items`` holds at most 200 entries, ``more`` counts the rest."""

    level: str
    code: str
    text: str
    items: tuple = ()
    more: int = 0


def finding(level, code, text, items=()):
    """A ``Finding`` with text and items cleaned by the text rule and the items cut to ``MAX_ITEMS``."""
    items = tuple(items)
    kept = tuple(clean_text(item, ITEM_CHARS) for item in items[:MAX_ITEMS])
    return Finding(level, code, clean_text(text, TEXT_CHARS), kept, max(0, len(items) - MAX_ITEMS))


@dataclasses.dataclass(frozen=True)
class JobFacts:
    """One queue job.  ``config_mode`` is ``"graph"``, ``"preset"`` or ``"basic"``; ``preset_path`` is the
    graph's or the preset origin's asset path, or ``None``; a job with no map or sequence has ``""``;
    ``graph_problem`` is what the farm refuses in the graph: ``"subgraphs"``, else the kinds of its Branch and Select
    nodes, else ``""`` (also for a job without a graph)."""

    index: int
    name: str
    enabled: bool
    map_path: str
    sequence_path: str
    config_mode: str
    preset_path: str | None
    has_audio_output: bool
    graph_problem: str

    def __post_init__(self):
        if self.config_mode not in CONFIG_MODES:
            raise ValueError(f"config_mode must be one of {', '.join(CONFIG_MODES)}, not {self.config_mode!r}")
        if self.graph_problem not in GRAPH_PROBLEMS:
            raise ValueError(f"unknown graph_problem {self.graph_problem!r}")


@dataclasses.dataclass(frozen=True)
class UprojectFacts:
    has_modules: bool
    enabled_plugins: tuple
    lists_sethlans: bool
    additional_plugin_dirs: tuple = ()  # ``AdditionalPluginDirectories`` as written


@dataclasses.dataclass(frozen=True)
class EditorFacts:
    """What the glue read on the game thread; ``build_stamp`` is ``None`` when the C++ module did not load."""

    engine_version: str
    project_file: str
    project_dir: str
    build_stamp: str | None = None
    dirty_packages: tuple = ()
    jobs: tuple = ()
    uproject: UprojectFacts | None = None
    uproject_error: str = ""
    project_plugins: tuple = ()  # (name, has_modules) pairs from ``project_plugin_names``


@dataclasses.dataclass(frozen=True)
class SendPlan:
    """The dialog's choices.  ``project_ticks`` counts the project ticks on (UP-PF-E12); ``project_mode`` is
    ``"new"`` or ``"existing"``; ``archive_mode`` ``"zip"`` or ``"existing"``; ``existing_zip`` an absolute
    local path or ``""``; ``ticked`` the indices of the jobs to send."""

    project_ticks: int
    project_mode: str
    project_name: str
    project_id: str
    project_engine_build: str
    archive_mode: str
    existing_zip: str
    ticked: tuple
    manager_addon_version: str
    manager_share_root: str
    addon_version: str


def is_sethlans(name):
    """The engine compares plugin names without case."""
    return name.lower() == PLUGIN_NAME.lower()


def _first_keys(pairs):
    """An object with the first of any repeated key (the engine's reader keeps the first)."""
    result = {}
    for key, value in pairs:
        result.setdefault(key, value)
    return result


def _json_file(path, what):
    """The parsed JSON of a file of at most 1 MiB; ``ValueError`` naming ``what`` otherwise."""
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(MAX_UPROJECT_BYTES + 1)
        if len(raw) > MAX_UPROJECT_BYTES:
            raise ValueError(f"the {what} is larger than 1 MiB")
        text = raw.decode('utf-8-sig')
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"the {what} cannot be read") from exc
    try:
        return json.loads(text, object_pairs_hook=_first_keys)
    except (ValueError, RecursionError) as exc:  # a malformed file, or a number too large to read
        raise ValueError(f"the {what} is not valid JSON") from exc


def _field(entry, key):
    """The value of ``key`` in a plugin entry, the key compared without case, the first match."""
    for name, value in entry.items():
        if isinstance(name, str) and name.lower() == key.lower():
            return value
    return None


_LEADING_INT = re.compile(r'\s*[+-]?([0-9]+)')


def _is_enabled(value):
    """The engine's ``ToBool``: ``true``, ``yes``, ``on`` (any case) are on, ``false``, ``no``, ``off`` off, else the
    leading integer of the text is non-zero; a number is on when it is not zero."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if not isinstance(value, str):
        return False
    word = value.lower()
    if word in ('true', 'yes', 'on'):
        return True
    if word in ('false', 'no', 'off'):
        return False
    found = _LEADING_INT.match(value)
    return found is not None and found.group(1).lstrip('0') != ''  # no int(): a 5,000-digit text must not fail


def _has_modules(data):
    modules = data.get('Modules') if isinstance(data, dict) else None
    return isinstance(modules, list) and bool(modules)


def _plugin_dirs(data):
    """``AdditionalPluginDirectories`` as the engine's ``TryGetStringArrayField`` reads it: the key without case
    (first match); string, number and true/false elements kept as text (``TryGetString`` converts them); the whole
    array ignored when it is not an array or an element is null, a list or an object."""
    dirs = _field(data, 'AdditionalPluginDirectories')
    if not isinstance(dirs, list):
        return ()
    found = []
    for item in dirs:
        if isinstance(item, bool):
            found.append('true' if item else 'false')
        elif isinstance(item, (str, int, float)):
            found.append(str(item))
        else:
            return ()
    return tuple(found)


def read_uproject(path):
    """``UprojectFacts`` from a ``.uproject`` as the engine reads it; ``ValueError`` when it cannot be read.

    ``Plugins`` and ``Modules`` are exact keys; inside a plugin entry ``Name`` and ``Enabled`` are found
    without regard to case; ``SethlansUnreal`` is compared without case.  A plugin's first entry decides
    (names compared without case), as the engine's project pass does.
    """
    data = _json_file(path, ".uproject")
    if not isinstance(data, dict):
        raise ValueError("the .uproject is not a JSON object")
    plugins = data.get('Plugins')
    decided = {}
    for entry in plugins if isinstance(plugins, list) else ():
        if isinstance(entry, dict) and isinstance(_field(entry, 'Name'), str):
            name = _field(entry, 'Name')
            decided.setdefault(name.lower(), (name, _is_enabled(_field(entry, 'Enabled'))))
    names = {name for name, enabled in decided.values() if enabled}
    return UprojectFacts(_has_modules(data), tuple(sorted(names)), any(is_sethlans(name) for name in names),
                         _plugin_dirs(data))


def _plain_dir_or_file(info):
    """True for a regular file or a folder that is not a link or a name-surrogate reparse point."""
    if paths.is_link(info):
        return False
    return stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)


def _list_folder(folder, budget):
    """``(sub-folders, [(plugin name, path)], entries seen)`` of one folder; links and special entries are left out."""
    subfolders, plugins = [], []
    try:
        with os.scandir(folder) as listing:
            entries = sorted(itertools.islice(listing, budget), key=lambda entry: entry.name)
    except OSError:
        return subfolders, plugins, 0
    for entry in entries:
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if not _plain_dir_or_file(info):
            continue
        if stat.S_ISDIR(info.st_mode):
            if entry.name.lower() != SKIPPED_FOLDER:
                subfolders.append(entry.path)
        elif entry.name.endswith(UPLUGIN_SUFFIX) and len(entry.name) > len(UPLUGIN_SUFFIX):
            plugins.append((entry.name[:-len(UPLUGIN_SUFFIX)], entry.path))
    return subfolders, plugins[:1], len(entries)


def _plugin_has_modules(path):
    try:
        return _has_modules(_json_file(path, ".uplugin"))
    except ValueError:
        return False


def project_plugin_names(project_dir):
    """``(name, has_modules)`` for each ``*.uplugin`` under ``<project>/Plugins/``, sorted, without Sethlans.

    Follows the engine's scan: no depth limit; a folder that holds a ``.uplugin`` is not entered further; folders
    named ``content`` (any case) are skipped; only the first ``.uplugin`` of a folder, by name, counts; ``.uplugin`` is
    matched with case; links and name-surrogate reparse points are
    not followed (``Plugins/`` itself is checked first); at most 10,000 entries are visited.  ``has_modules`` is
    whether the plugin's ``Modules`` list is not empty (a malformed file counts as none).
    """
    root = os.path.join(project_dir, 'Plugins')
    try:
        if not _plain_dir_or_file(os.lstat(root)):
            return ()
    except OSError:
        return ()
    found, pending, budget = {}, [root], MAX_PLUGIN_ENTRIES
    while pending and budget > 0:
        subfolders, plugins, seen = _list_folder(pending.pop(), budget)
        budget -= seen
        for name, path in plugins:
            if not is_sethlans(name):
                found[name] = found.get(name, False) or _plugin_has_modules(path)
        if not plugins:
            pending.extend(reversed(subfolders))
    return tuple(sorted(found.items()))
