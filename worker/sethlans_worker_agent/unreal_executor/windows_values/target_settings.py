# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Windows values another system must be given, and the platform settings that stop or only warn (#755).

``read(files, target)`` compares what Windows would use with what ``target``
would use and returns the entries for the one ``-ini:Engine:`` token
(UL-PIC-7), what refuses the project (UL-PIC-2, UL-PIC-8) and what is only
worth a warning. The shader model 6 target of the system is not among the
entries: every start has it already.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

from sethlans_worker_agent.unreal_executor.windows_values import key_table
from sethlans_worker_agent.unreal_executor.windows_values.ini_layers import Branch, ConfigFiles, IniValue
from sethlans_worker_agent.unreal_executor.windows_values.systems import WINDOWS, ConfigSystem
from sethlans_worker_agent.unreal_executor.windows_values.wording import MAX_LOG_TEXT, clean, say

ENGINE = 'Engine'
OLD_SHADER_MODEL = "This project uses the older shader model; the farm renders it on Windows only."
NO_DISTANCE_FIELDS = ("This project turns distance fields off for Windows only (bEnableDistanceFields in {source}). "
                      "The farm renders it on Windows only.")
NOT_CARRIED = ("This project's Windows setting {key} ({source}) has a value that cannot be passed to Unreal on {system}. "
               "The farm renders it on Windows only.")
NAME_NOT_CARRIED = ("This project's Windows setting {key} ({source}) names a plugin that cannot be passed to Unreal on "
                    "{system}. Name the same plugin in the project's {system} settings too, or render it on Windows.")
NO_EFFECT = "The project's Windows setting {key} ({source}) has no effect on {system}; it was not checked for a difference."
FROM_ENGINE = "the engine's settings"

Entry = Tuple[str, str, str]   # (section, key, value), as the command line takes it


@dataclass
class TargetSettings:
    entries: List[Entry] = field(default_factory=list)
    refusals: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    ray_tracing_mode: str = key_table.FULL
    sound_plugins: Dict[str, str] = field(default_factory=dict)   # key -> the name the project gives


def _mode(branch: Branch, system: ConfigSystem) -> Tuple[str, IniValue]:
    """The ray tracing mode in effect (the older switch wins when it is there) and the value it came from."""
    old = branch.last(system.target_settings, key_table.OLD_RAY_TRACING)
    if old.text:
        return key_table.FULL if key_table.to_bool(old.text) else key_table.DISABLED, old
    found = branch.last(system.target_settings, key_table.RAY_TRACING_MODE)
    word = (found.text or key_table.FULL).lower()
    known = {mode.lower(): mode for mode in (key_table.FULL, key_table.INLINE)}
    return known.get(word, key_table.DISABLED), found


def _ray_tracing(result: TargetSettings, windows: Branch, other: Branch, target: ConfigSystem) -> None:
    mode, value = _mode(windows, WINDOWS)
    result.ray_tracing_mode = mode
    if mode == _mode(other, target)[0]:
        return
    result.entries.append((target.target_settings, key_table.RAY_TRACING_MODE, mode))
    if not other.last(target.target_settings, key_table.OLD_RAY_TRACING).text:
        return
    if mode == key_table.INLINE:  # the older switch would win, and it knows on and off only
        result.refusals.append(say(NOT_CARRIED, key=key_table.RAY_TRACING_MODE, system=target.label,
                                   source=value.source or FROM_ENGINE))
        return
    result.entries.append((target.target_settings, key_table.OLD_RAY_TRACING, str(mode == key_table.FULL)))


def _passed(result: TargetSettings, windows: Branch, other: Branch, target: ConfigSystem) -> None:
    for key in key_table.PASSED:
        value = windows.last(key.section or WINDOWS.target_settings, key.name)
        section = key.section or target.target_settings
        meant = key_table.meaning(key, value.text)
        if key.kind == key_table.NAME and meant:
            result.sound_plugins[key.name] = clean(value.text, MAX_LOG_TEXT)
        if meant == key_table.meaning(key, other.last(section, key.name).text):
            continue
        is_name = key.kind == key_table.NAME
        text = str(meant) if is_name else value.text or key.default
        if key_table.can_be_carried(text) or is_name and not text:   # an empty name turns the other system's plugin off
            result.entries.append((section, key.name, text))
        else:
            result.refusals.append(say(NAME_NOT_CARRIED if is_name else NOT_CARRIED, key=key.name,
                                       source=value.source or FROM_ENGINE, system=target.label))


def _shader_model(result: TargetSettings, windows: Branch) -> None:
    formats = {value.text.lower() for name in key_table.SHADER_FORMATS
               for value in windows.values(WINDOWS.target_settings, name)}
    if key_table.SM6_FORMAT.lower() not in formats:
        result.refusals.append(OLD_SHADER_MODEL)


def _other_settings(result: TargetSettings, windows: Branch, target: ConfigSystem) -> None:
    fields = windows.last(WINDOWS.target_settings, key_table.DISTANCE_FIELDS)
    if fields.text and not key_table.to_bool(fields.text):
        result.refusals.append(say(NO_DISTANCE_FIELDS, source=fields.source or FROM_ENGINE))
    for name in windows.keys(WINDOWS.target_settings):
        source = windows.last(WINDOWS.target_settings, name).source
        if source and name.lower() not in key_table.KNOWN:
            result.warnings.append(say(NO_EFFECT, key=name, source=source, system=target.label))


def read(files: ConfigFiles, target: ConfigSystem) -> TargetSettings:
    windows, other = files.branch(WINDOWS, ENGINE), files.branch(target, ENGINE)
    result = TargetSettings()
    _shader_model(result, windows)
    _ray_tracing(result, windows, other, target)
    _passed(result, windows, other, target)
    _other_settings(result, windows, target)
    return result
