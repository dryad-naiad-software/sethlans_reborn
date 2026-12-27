# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Lines a project has for one system only, outside the platform settings (#755, UL-PIC-8).

``refusals(files, target)`` looks at the project's Windows files (its plugins'
too) and at the two device profiles that are active in a render on Windows. A
line counts when it is a console variable or stands in a section that shapes
the picture or sound. It is no fault when the value is the same on ``target``
anyway, when it is passed (``key_table.PASSED``) or when it only concerns
Direct3D. Everything else refuses the project, naming the key and the file.

The same lines for ``target`` only are a warning: the project's author may want
them there, but the picture or sound can then differ from Windows.

What Unreal saved on Windows (``Saved/Config/WindowsEditor``) is a warning too:
quality levels and settings a user changed there, which only Windows reads back.
"""
import re
from typing import Dict, List, Set, Tuple

from sethlans_worker_agent.unreal_executor import ini_text
from sethlans_worker_agent.unreal_executor.ini_text import IniLine
from sethlans_worker_agent.unreal_executor.windows_values import key_table
from sethlans_worker_agent.unreal_executor.windows_values.ini_layers import Branch, ConfigFiles
from sethlans_worker_agent.unreal_executor.windows_values.systems import WINDOWS, ConfigSystem
from sethlans_worker_agent.unreal_executor.windows_values.wording import say

DEVICE_PROFILES = 'DeviceProfiles'
MESSAGE = ("This project sets {key} for Windows only ({source}). Move it to DefaultEngine.ini to render it on "
           "{system} too.")
TARGET_ONLY = ("This project sets {key} for {system} only ({source}), so its picture or sound can differ from the one on "
               "Windows.")
SAVED = 'Saved/Config/WindowsEditor/{}.ini'
SAVED_LEVELS = ("Unreal on Windows saved quality levels in this project ({source}), which it does not read on {system}, so "
                "the picture can differ from the one on Windows.")
SAVED_SETTING = ("Unreal on Windows saved {key} in this project ({source}), which it does not read on {system}, so the "
                 "picture or sound can differ from the one on Windows.")
PROFILE_WARNING = "The project's {section} sets {key} ({source}), which has no effect on {system}."

_CVAR_NAME = re.compile(r'[A-Za-z]\w*(?:\.\w+)+', re.ASCII)
_CVAR_SECTIONS = ('systemsettings', 'consolevariables')
_PICTURE_SECTIONS = ('audio', 'texturestreaming')
_PICTURE_PREFIXES = ('/script/engine.renderer', 'shaderplatformconfig ')
_SCALABILITY = re.compile(r'\w+@\w+', re.ASCII)   # a scalability group: [ShadowQuality@3]
_DIRECT3D = ('d3d12.', 'r.d3d12.', 'r.d3d11.')
_WITHOUT_EFFECT = ('r.freeskeletalmeshbuffers',)  # does nothing for mesh data in an editor build


def _harmless(name: str) -> bool:
    return name.lower().startswith(_DIRECT3D) or name.lower() in _WITHOUT_EFFECT


def _counts(section: str, key: str) -> bool:
    folded = section.lower()
    return (_CVAR_NAME.fullmatch(key) is not None or folded in _CVAR_SECTIONS + _PICTURE_SECTIONS
            or folded.startswith(_PICTURE_PREFIXES) or _SCALABILITY.fullmatch(section) is not None)


def _texts(branch: Branch, section: str, key: str) -> List[str]:
    return [value.text for value in branch.values(section, key)]


def _file_lines(files: ConfigFiles, own: ConfigSystem, other: ConfigSystem) -> Dict[str, str]:
    """``{key: file}`` of the lines in the files only ``own`` reads that make a difference to ``other``."""
    found: Dict[str, str] = {}
    judged: Set[Tuple[str, str, str]] = set()   # a key is compared once, however often it stands there
    for kind, rel in files.system_files(own, other):
        if kind.lower() == DEVICE_PROFILES.lower():
            continue
        here, there = files.branch(own, kind), files.branch(other, kind)
        for line in files.lines(rel):
            place = (kind.lower(), ini_text.folded(line.section), line.key.lower())
            if place in judged:
                continue
            judged.add(place)
            if place[1] == own.target_settings.lower() or not _counts(line.section, line.key) \
                    or _harmless(line.key) or key_table.is_passed(line.section, line.key):
                continue
            if _texts(here, line.section, line.key) != _texts(there, line.section, line.key):
                found.setdefault(line.key, rel)
    return found


def _profile_values(branch: Branch, system: ConfigSystem) -> Dict[str, Tuple[str, str, str]]:
    """``{folded CVar: (name, value, file)}`` the active profiles of ``system`` set."""
    found = {}
    for section in system.device_profiles:
        for item in branch.values(section, 'CVars'):
            name, _, value = item.text.partition('=')
            found[name.strip().lower()] = (name.strip(), value.strip(), item.source)
        for key in branch.keys(section):
            value = branch.last(section, key)
            if _CVAR_NAME.fullmatch(key) and value.text:
                found[key.lower()] = (key, value.text, value.source)
    return found


def _profile_lines(files: ConfigFiles, own: ConfigSystem, other: ConfigSystem) -> Dict[str, str]:
    here = _profile_values(files.branch(own, DEVICE_PROFILES), own)
    there = _profile_values(files.branch(other, DEVICE_PROFILES), other)
    return {name: source for folded, (name, value, source) in here.items()
            if source and not _harmless(name) and there.get(folded, ('', None))[1] != value}


def _differences(files: ConfigFiles, own: ConfigSystem, other: ConfigSystem) -> List[Tuple[str, str]]:
    """``(key, file)`` of what the project sets for ``own`` and not for ``other``."""
    return sorted({**_profile_lines(files, own, other), **_file_lines(files, own, other)}.items())


def refusals(files: ConfigFiles, target: ConfigSystem) -> List[str]:
    return [say(MESSAGE, key=key, source=source, system=target.label)
            for key, source in _differences(files, WINDOWS, target)]


def _profile_warnings(files: ConfigFiles, target: ConfigSystem) -> List[str]:
    """What else the project sets in the two Windows profiles (texture groups, a parent profile ...)."""
    branch = files.branch(WINDOWS, DEVICE_PROFILES)
    found = ((section, key, branch.last(section, key).source)
             for section in WINDOWS.device_profiles for key in branch.keys(section))
    return [say(PROFILE_WARNING, section=section, key=key, source=source, system=target.label)
            for section, key, source in found
            if source and key.lower() not in ('cvars', 'devicetype') and not _CVAR_NAME.fullmatch(key)]


def _saved_lines(files: ConfigFiles, kind: str) -> Tuple[str, Tuple[IniLine, ...]]:
    real = files.project.find(SAVED.format(kind))
    return (real, files.lines(real)) if real is not None else ('', ())


def _saved_warnings(files: ConfigFiles, target: ConfigSystem) -> List[str]:
    source, lines = _saved_lines(files, 'GameUserSettings')
    found = [say(SAVED_LEVELS, source=source, system=target.label)] \
        if any(line.section.lower() == 'scalabilitygroups' for line in lines) else []
    source, lines = _saved_lines(files, 'Engine')
    keys = {line.key.lower(): line.key for line in lines if _counts(line.section, line.key) and not _harmless(line.key)}
    return found + [say(SAVED_SETTING, key=key, source=source, system=target.label) for key in keys.values()]


def warnings(files: ConfigFiles, target: ConfigSystem) -> List[str]:
    other = [say(TARGET_ONLY, key=key, source=source, system=target.label)
             for key, source in _differences(files, target, WINDOWS)]
    return _saved_warnings(files, target) + _profile_warnings(files, target) + other
