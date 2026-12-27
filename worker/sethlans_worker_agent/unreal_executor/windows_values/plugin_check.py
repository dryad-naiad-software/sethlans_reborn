# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Whether a project's code and plugins exist for another system (#755, UL-PIC-5).

* a project with modules needs ``Binaries/<system>/UnrealEditor.modules``;
* so does every enabled project plugin with editor modules;
* an engine plugin that the project, or one of its plugins, turns on must
  have a module a render loads on this system, when it has one on Windows.
  It only warns when some of the modules are missing (RigLogic, which every
  MetaHuman needs, lacks a test module), when the plugin changes no picture
  and no sound (``harmless_plugins``) and for a media player: the videos are
  reported from the log. Plugins the engine turns on by itself are the
  engine's own business.

Plugins the farm turns off are left out. What an engine plugin turns on in
turn is not judged: the engine's own plugins do that for every project.
"""
from dataclasses import dataclass
from typing import Dict, List, Mapping, Tuple

from sethlans_worker_agent.unreal_executor import farm_defaults
from sethlans_worker_agent.unreal_executor.missing_plugin import json_field
from sethlans_worker_agent.unreal_executor.windows_values import descriptors, harmless_plugins
from sethlans_worker_agent.unreal_executor.windows_values.file_tree import TOO_MUCH, FileTree, ProjectFileProblem
from sethlans_worker_agent.unreal_executor.windows_values.systems import WINDOWS, ConfigSystem
from sethlans_worker_agent.unreal_executor.windows_values.wording import say

NO_PROJECT_BUILD = ("This project has its own code without a {system} build ({file} is missing). Build it for {system} "
                    "and send it again, or render it on Windows.")
NO_PLUGIN_BUILD = ("The project's plugin {name} has no {system} build ({file} is missing). Add one and send the project "
                   "again, or render it on Windows.")
NOT_ON_SYSTEM = "This project uses the Unreal plugin {name}, which does not exist on {system}. Render it on Windows."
NOT_INSTALLED = "This project needs the Unreal plugin {name}, which is not in the Unreal Engine of this computer."
PARTS_MISSING = "These parts of the Unreal plugin {name} do not exist on {system}: {modules}."
HARMLESS = "This project turns on the Unreal plugin {name}, which does not exist on {system}. It changes no picture or sound."
NO_MEDIA_PLAYER = "This project uses the media player plugin {name}, which does not exist on {system}."

_FARM_OFF = frozenset(name.lower() for name in farm_defaults.DISABLED_PLUGINS)
_ENGINE_FOLDERS = ('Plugins', 'Platforms')
_PROJECT_FOLDERS = ('Plugins', 'Mods')
_MEDIA_FOLDER = 'plugins/media/'
MAX_PLUGIN_FOLDERS = 100   # a project may list


@dataclass(frozen=True)
class PluginCheck:
    refusals: Tuple[str, ...]
    warnings: Tuple[str, ...]
    plugins: Tuple[str, ...]   # the folders of the enabled project plugins


def _name(rel: str) -> str:
    return rel.rpartition('/')[2][:-len('.uplugin')]


def _folder(rel: str) -> str:
    return rel.rpartition('/')[0]


def _by_name(files: List[str]) -> Dict[str, str]:
    found: Dict[str, str] = {}
    for rel in files:
        found.setdefault(_name(rel).lower(), rel)
    return found


def _project_folders(uproject: dict) -> List[str]:
    """The folders Unreal looks for project plugins in; one outside the project is not in the work copy."""
    listed = json_field(uproject, 'AdditionalPluginDirectories')
    more = [item.replace('\\', '/').strip('/') for item in listed if isinstance(item, str)] \
        if isinstance(listed, list) else []
    inside = list(dict.fromkeys(item for item in more if item and ':' not in item
                                and not {'.', '..', ''} & set(item.split('/'))))
    if len(inside) > MAX_PLUGIN_FOLDERS:
        raise ProjectFileProblem(TOO_MUCH)
    return list(_PROJECT_FOLDERS) + inside


def _on_by_default(descriptor: dict, in_project: bool) -> bool:
    """``EnabledByDefault``; without the field a project's plugin is on and an engine plugin is off."""
    known = json_field(descriptor, 'EnabledByDefault')
    return in_project if known is None else descriptors.flag(descriptor, 'EnabledByDefault')


def _listed(uproject: dict) -> Tuple[set, set]:
    """The names the project's own list mentions, and those among them it turns off: its word wins over a plugin's."""
    listed = {descriptors.text(item, 'Name').lower() for item in descriptors.items(uproject, 'Plugins')}
    return listed, listed - set(descriptors.enabled_references(uproject, WINDOWS.module_platform))


def _enabled_project_plugins(project: FileTree, uproject: dict, listed: set, turned_off: set) \
        -> Dict[str, Tuple[str, dict]]:
    """``{folded name: (file, descriptor)}`` of the project's plugins that are on in the editor on Windows."""
    platform = WINDOWS.module_platform
    found = _by_name([rel for folder in _project_folders(uproject) for rel in project.plugin_files(folder)])
    loaded = {name: (rel, descriptors.load(project, rel)) for name, rel in found.items() if name not in _FARM_OFF}
    pending = list(descriptors.enabled_references(uproject, platform))
    pending += [name for name, (_rel, data) in loaded.items() if name not in listed and _on_by_default(data, True)]
    enabled: Dict[str, Tuple[str, dict]] = {}
    while pending:
        name = pending.pop()
        if name in loaded and name not in enabled and name not in turned_off:
            enabled[name] = loaded[name]
            pending += descriptors.enabled_references(loaded[name][1], platform)
    return dict(sorted(enabled.items()))


def _engine_plugin(engine: FileTree, rel: str, reference: Mapping, target: ConfigSystem) -> Tuple[str, str]:
    """``(refusal, warning)`` for one engine plugin that is turned on."""
    data = descriptors.load(engine, rel)
    if _on_by_default(data, False):
        return '', ''
    here = descriptors.render_modules(data, target.module_platform) \
        if descriptors.allows_platform(reference, target.module_platform) else []
    missing = [name for name in descriptors.render_modules(data, WINDOWS.module_platform) if name not in here]
    if here or not missing:
        missing = [name for name in missing if not name.endswith('Test')]
        return '', say(PARTS_MISSING, name=_name(rel), system=target.label, modules=', '.join(missing)) \
            if missing else ''
    if rel.lower().startswith(_MEDIA_FOLDER):
        return '', say(NO_MEDIA_PLAYER, name=_name(rel), system=target.label)
    if _name(rel).lower() in harmless_plugins.NAMES:
        return '', say(HARMLESS, name=_name(rel), system=target.label)
    return say(NOT_ON_SYSTEM, name=_name(rel), system=target.label), ''


def _engine_plugins(engine: FileTree, references: Dict[str, dict], target: ConfigSystem) -> Tuple[List[str], List[str]]:
    if not references:
        return [], []
    known = _by_name([rel for folder in _ENGINE_FOLDERS for rel in engine.plugin_files(folder)])
    refusals, warnings = [], []
    for name, reference in sorted(references.items()):
        if name in known:
            refusal, warning = _engine_plugin(engine, known[name], reference, target)
            refusals += [refusal] if refusal else []
            warnings += [warning] if warning else []
        elif not descriptors.flag(reference, 'Optional'):
            refusals.append(say(NOT_INSTALLED, name=descriptors.text(reference, 'Name')))
    return refusals, warnings


def _missing_file(project: FileTree, folder: str, target: ConfigSystem) -> str:
    """The module list the editor needs in ``folder``, when it is not there."""
    rel = f'Binaries/{target.module_platform}/UnrealEditor.modules'
    rel = f'{folder}/{rel}' if folder else rel
    return '' if project.find(rel) is not None else rel


def check(engine: FileTree, project: FileTree, uproject_file: str, target: ConfigSystem) -> PluginCheck:
    uproject = descriptors.load(project, uproject_file)
    listed, turned_off = _listed(uproject)
    enabled = _enabled_project_plugins(project, uproject, listed, turned_off)
    refusals: List[str] = []
    missing = _missing_file(project, '', target) if descriptors.items(uproject, 'Modules') else ''
    if missing:
        refusals.append(say(NO_PROJECT_BUILD, system=target.label, file=missing))
    references = descriptors.enabled_references(uproject, WINDOWS.module_platform)
    for rel, data in enabled.values():
        for name, reference in descriptors.enabled_references(data, WINDOWS.module_platform).items():
            references.setdefault(name, reference)
        missing = _missing_file(project, _folder(rel), target) \
            if descriptors.built_modules(data, WINDOWS.module_platform) else ''
        if missing:
            refusals.append(say(NO_PLUGIN_BUILD, name=_name(rel), system=target.label, file=missing))
    settled = {*enabled, *_FARM_OFF, *turned_off}
    others = {name: item for name, item in references.items() if name not in settled}
    more, warnings = _engine_plugins(engine, others, target)
    return PluginCheck(tuple(refusals + more), tuple(warnings), tuple(_folder(rel) for rel, _data in enabled.values()))
