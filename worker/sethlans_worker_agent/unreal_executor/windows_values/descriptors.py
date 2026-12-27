# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reading ``.uproject`` and ``.uplugin`` files as Unreal 5.8.4 does (#755, UL-PIC-5).

The engine accepts a comma after the last item (some of its own plugins have
one), matches field names without case, keeps the first of a repeated field
and still knows the older names of the platform and target lists
(``ModuleDescriptor.cpp``, ``PluginReferenceDescriptor.cpp``).
"""
import json
import re
from typing import Dict, List

from sethlans_worker_agent.unreal_executor.missing_plugin import first_keys, is_enabled, json_field
from sethlans_worker_agent.unreal_executor.windows_values.file_tree import FileTree

EDITOR_TARGET = 'Editor'
_OLD_NAMES = {'PlatformAllowList': 'WhitelistPlatforms', 'PlatformDenyList': 'BlacklistPlatforms',
              'TargetAllowList': 'WhitelistTargets', 'TargetDenyList': 'BlacklistTargets'}
# A string, also one that is never closed (so a hostile file costs one pass), or a comma before a closing bracket.
_STRING_OR_COMMA = re.compile(r'"(?:[^"\\]|\\.)*(?:"|\\?\Z)|,(?=\s*[\]}])', re.DOTALL)

# Module types that a farm render never loads: it runs the editor program as a game.
_NOT_IN_A_RENDER = frozenset({'program', 'editor', 'editornocommandlet', 'editorandprogram', 'cookedonly'})


def decode(text: str, pairs=first_keys) -> object:
    """The JSON value of a descriptor's text; ``ValueError`` or ``RecursionError`` when it has none."""
    return json.loads(_STRING_OR_COMMA.sub(lambda found: '' if found.group() == ',' else found.group(), text),
                      object_pairs_hook=pairs)


def load(tree: FileTree, rel: str) -> dict:
    """The decoded file; a file Unreal cannot use either is a problem of ``tree``."""
    text = tree.text(rel)
    if text is None:
        raise tree.refuse(rel, "is missing.")
    try:
        data = decode(text)
    except (ValueError, RecursionError) as exc:
        raise tree.refuse(rel, "is not a valid Unreal project or plugin file.") from exc
    if not isinstance(data, dict):
        raise tree.refuse(rel, "is not a valid Unreal project or plugin file.")
    return data


def items(descriptor: dict, name: str) -> List[dict]:
    """The objects of a list field (``Modules``, ``Plugins``)."""
    found = json_field(descriptor, name)
    return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []


def text(entry: dict, name: str) -> str:
    found = json_field(entry, name)
    return found if isinstance(found, str) else ''


def flag(entry: dict, name: str) -> bool:
    return is_enabled(json_field(entry, name))


def names(entry: dict, name: str) -> List[str]:
    """A list of names in lower case, also under its older field name."""
    found = json_field(entry, name)
    if not isinstance(found, list) and name in _OLD_NAMES:
        found = json_field(entry, _OLD_NAMES[name])
    return [item.lower() for item in found if isinstance(item, str)] if isinstance(found, list) else []


def _allows(entry: dict, allow: str, deny: str, wanted: str, explicit: bool = False) -> bool:
    allowed = names(entry, allow)
    return (wanted.lower() in allowed or not allowed and not explicit) and wanted.lower() not in names(entry, deny)


def allows_platform(entry: dict, platform: str) -> bool:
    """Whether a module or a plugin reference is there on ``platform``."""
    return _allows(entry, 'PlatformAllowList', 'PlatformDenyList', platform, flag(entry, 'HasExplicitPlatforms'))


def in_the_editor(entry: dict) -> bool:
    return _allows(entry, 'TargetAllowList', 'TargetDenyList', EDITOR_TARGET)


def built_modules(descriptor: dict, platform: str) -> List[dict]:
    """The modules the editor program of ``platform`` has a file for."""
    return [module for module in items(descriptor, 'Modules')
            if text(module, 'Type').lower() != 'program' and in_the_editor(module) and allows_platform(module, platform)]


def render_modules(descriptor: dict, platform: str) -> List[str]:
    """The names of the modules a render on ``platform`` loads."""
    listed = names(descriptor, 'SupportedTargetPlatforms')
    if listed and platform.lower() not in listed:
        return []
    return [text(module, 'Name') for module in built_modules(descriptor, platform)
            if text(module, 'Type').lower() not in _NOT_IN_A_RENDER]


def enabled_references(descriptor: dict, platform: str) -> Dict[str, dict]:
    """``{folded name: reference}`` of the plugins a project or plugin turns on in the editor on ``platform``."""
    first: Dict[str, dict] = {}
    for reference in items(descriptor, 'Plugins'):
        first.setdefault(text(reference, 'Name').lower(), reference)
    return {name: reference for name, reference in first.items()
            if name and flag(reference, 'Enabled') and allows_platform(reference, platform) and in_the_editor(reference)}
