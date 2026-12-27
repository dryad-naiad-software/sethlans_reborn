# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The value a config key has on one system (#755).

``ConfigFiles.branch(system, kind)`` reads the files of one config kind
(``Engine``, ``DeviceProfiles``, ...) in Unreal's order (``ConfigHierarchy.h``,
5.8.4): engine base, the system's engine base, the project's ``Default`` and
``Generated`` files, the system's engine file, the project's file for the
system, the project's ``User`` file, then the files of enabled project
plugins. A layer for a system is read once per folder of its parent chain,
from ``Config/<system>`` and from ``Platforms/<system>/Config``.

Every value keeps the project file it came from (``''``: the engine). Section
names and keys ignore case, as in Unreal. A project may bring ``MAX_LINES``
lines; every one costs the same, however often its key comes again.
"""
from itertools import islice
from typing import Dict, Iterator, List, NamedTuple, Sequence, Tuple

from sethlans_worker_agent.unreal_executor import ini_text
from sethlans_worker_agent.unreal_executor.windows_values.file_tree import TOO_MUCH, FileTree, ProjectFileProblem
from sethlans_worker_agent.unreal_executor.windows_values.systems import ConfigSystem

MAX_LINES = 200_000   # key lines of the project's files in one check


class IniValue(NamedTuple):
    text: str
    source: str   # the project file, '' for the engine's own


_UNSET = IniValue('', '')


class _Values:
    """The values of one key in order, with each text's places, so that no command has to search."""
    __slots__ = ('items', 'places', 'count')

    def __init__(self):
        self.items: Dict[int, IniValue] = {}
        self.places: Dict[str, List[int]] = {}   # rising, so the last one is the newest
        self.count = 0

    def add(self, value: IniValue) -> None:
        self.count += 1
        self._put(self.count, value)

    def _put(self, place: int, value: IniValue) -> None:
        self.items[place] = value
        self.places.setdefault(value.text, []).append(place)

    def replace_last(self, value: IniValue) -> None:
        if not self.items:
            self.add(value)
            return
        place = next(reversed(self.items))
        self._forget(self.items[place].text)
        self._put(place, value)

    def _forget(self, text: str) -> int:
        places = self.places[text]
        place = places.pop()
        if not places:
            del self.places[text]
        return place

    def remove(self, text: str) -> None:
        """The newest value with this text, if there is one (``RemoveSingleStable``)."""
        if text in self.places:
            del self.items[self._forget(text)]

    def clear(self) -> None:
        self.items.clear()
        self.places.clear()


class Branch:
    """The combined values of one config kind on one system."""

    def __init__(self):
        self._values: Dict[Tuple[str, str], _Values] = {}
        self._names: Dict[str, Dict[str, str]] = {}   # section -> key -> the key as first written

    def apply(self, line: ini_text.IniLine, source: str) -> None:
        """``FConfigFile::ProcessCommand``; the keyed-struct commands (``@``, ``*``) add no value."""
        section, key = ini_text.folded(line.section), line.key.lower()
        self._names.setdefault(section, {}).setdefault(key, line.key)
        values = self._values.get((section, key))
        if values is None:
            values = self._values[section, key] = _Values()
        if line.command == '':
            values.replace_last(IniValue(line.value, source))
        elif line.command == '.' or line.command == '+' and line.value not in values.places:
            values.add(IniValue(line.value, source))
        elif line.command == '-':
            values.remove(line.value)
        elif line.command in ('!', '^'):
            values.clear()

    def values(self, section: str, key: str) -> Tuple[IniValue, ...]:
        found = self._values.get((section.lower(), key.lower()))
        return tuple(found.items.values()) if found else ()

    def last(self, section: str, key: str) -> IniValue:
        """The value a single setting gets; an empty one when it is not set."""
        found = self._values.get((section.lower(), key.lower()))
        return next(reversed(found.items.values()), _UNSET) if found else _UNSET

    def keys(self, section: str) -> List[str]:
        """Every key any line of ``section`` names, spelled as first written."""
        return list(self._names.get(section.lower(), {}).values())


def _system_folders(system: ConfigSystem) -> Iterator[Tuple[str, str]]:
    for pattern in ('Config/{}', 'Platforms/{}/Config'):
        for name in system.chain:
            yield pattern.format(name), name


def _stem(rel: str) -> str:
    return rel.rpartition('/')[2][:-len('.ini')]


class ConfigFiles:
    """The config files of an engine and a project; ``plugins``: the folders of the enabled project plugins."""

    def __init__(self, engine: FileTree, project: FileTree, plugins: Sequence[str] = ()):
        self.engine, self.project, self.plugins = engine, project, tuple(plugins)
        self._branches: Dict[Tuple[str, str], Branch] = {}
        self._of_plugins: Dict[str, Dict[str, List[str]]] = {}
        self._parsed: Dict[str, Tuple[ini_text.IniLine, ...]] = {}
        self._count = 0

    def _plugin_files(self, system: ConfigSystem) -> Dict[str, List[str]]:
        """``{folded kind: files}`` of the plugins, each plugin's shared file before its files for the system."""
        if system.ini_name not in self._of_plugins:
            found: Dict[str, List[str]] = {}
            for plugin in self.plugins:
                for name in ('', *system.chain):
                    folder = f'{plugin}/Config/{name}' if name else f'{plugin}/Config'
                    for rel in self.project.files(folder, '.ini'):
                        if _stem(rel).lower().startswith(name.lower()):
                            found.setdefault(_stem(rel)[len(name):].lower(), []).append(rel)
            self._of_plugins[system.ini_name] = found
        return self._of_plugins[system.ini_name]

    def _layers(self, system: ConfigSystem, kind: str) -> Iterator[Tuple[FileTree, str]]:
        folders = list(_system_folders(system))
        yield self.engine, 'Config/Base.ini'
        yield self.engine, f'Config/Base{kind}.ini'
        yield from ((self.engine, f'{folder}/Base{name}{kind}.ini') for folder, name in folders)
        yield self.project, f'Config/Default{kind}.ini'
        yield self.project, f'Config/Generated{kind}.ini'
        yield from ((self.engine, f'{folder}/{name}{kind}.ini') for folder, name in folders)
        yield from ((self.project, f'{folder}/{name}{kind}.ini') for folder, name in folders)
        yield from ((self.project, f'{folder}/Generated{name}{kind}.ini') for folder, name in folders)
        yield self.project, f'Config/User{kind}.ini'
        yield from ((self.project, rel) for rel in self._plugin_files(system).get(kind.lower(), ()))

    def branch(self, system: ConfigSystem, kind: str) -> Branch:
        key = (system.ini_name, kind.lower())
        if key not in self._branches:
            branch = Branch()
            for tree, rel in self._layers(system, kind):
                real = tree.find(rel)
                if real is None:
                    continue
                of_engine = tree is self.engine
                for line in self._engine_lines(real) if of_engine else self.lines(real):
                    branch.apply(line, '' if of_engine else real)
            self._branches[key] = branch
        return self._branches[key]

    def _engine_lines(self, rel: str) -> Iterator[ini_text.IniLine]:
        try:
            yield from ini_text.parse(self.engine.text(rel))
        except ini_text.SectionTooLong as exc:
            raise self.engine.refuse(rel, "has a section name that is too long.") from exc

    def system_files(self, system: ConfigSystem, other: ConfigSystem) -> List[Tuple[str, str]]:
        """``(kind, path)`` of the project's files, and its plugins', that ``system`` reads and ``other`` does not."""
        return [item for name in system.chain if name not in other.chain for item in self._named(name)]

    def _named(self, name: str) -> List[Tuple[str, str]]:
        folders = [f'Config/{name}', f'Platforms/{name}/Config'] + [f'{plugin}/Config/{name}' for plugin in self.plugins]
        found = []
        for rel in (rel for folder in folders for rel in self.project.files(folder, '.ini')):
            for prefix in (name, f'Generated{name}'):
                if _stem(rel).lower().startswith(prefix.lower()) and len(_stem(rel)) > len(prefix):
                    found.append((_stem(rel)[len(prefix):], rel))
        return found

    def lines(self, rel: str) -> Tuple[ini_text.IniLine, ...]:
        """The key lines of one project file, by its real spelling."""
        if rel not in self._parsed:
            try:
                found = tuple(islice(ini_text.parse(self.project.text(rel) or ''), MAX_LINES - self._count + 1))
            except ini_text.SectionTooLong as exc:
                raise ProjectFileProblem(TOO_MUCH) from exc
            self._count += len(found)
            if self._count > MAX_LINES:
                raise ProjectFileProblem(TOO_MUCH)
            self._parsed[rel] = found
        return self._parsed[rel]
