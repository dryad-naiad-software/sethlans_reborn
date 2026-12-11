# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pre-flight check: facts, plan, connection and settings give findings (UP-PF-2..4).

``evaluate`` is pure and covers every code that needs no file or network
access: E1-E9, E11 (its path part), E10 (the empty part), E12-E15, W1-W3,
W5, W6, N1, N4 and N5.  The child adds E10 (reachable, a folder), W7, N2,
N3 and the zip checks.  Errors block the send, warnings can be skipped,
notes are only shown.
"""

import os
import sys

from .. import _build
from . import paths
from .errors import clean_text
from .facts import ERROR, NOTE, WARNING, finding, is_sethlans
from .rules import (FARM_PLUGINS, VIA_MOVIE_RENDER_PIPELINE, editor_build, parse_build, shares_match,
                    validate_object_path, validate_share_relpath, validate_unc_dir, validate_uproject_relpath)

NAME_MIN, NAME_MAX = 4, 40
VERSION_CHARS = 32

TEXTS = {
    'UP-PF-E1': "Connect to a manager first (Tools > Sethlans > Connection…).",
    'UP-PF-E2': "The farm renders Unreal {series} only; this editor is {version}.",
    'UP-PF-E3': "Tick at least one job.",
    'UP-PF-E4': "{job}: the farm needs a map, a sequence and a saved, unchanged preset or graph. "
                "Save the job's settings as a preset asset.",
    'UP-PF-E5': "{job}: '{path}' has characters the farm does not accept (letters, digits, '_' and '-' only).",
    'UP-PF-E6': "Save these first; the farm gets the saved files:",
    'UP-PF-E7': "The project folder or file name cannot be used by the farm: {reason}.",
    'UP-PF-E8': "The project lists the Sethlans plugin. Remove it from the project's plugin list: the plugin is on "
                "for every project by default, and the project should not depend on it.",
    'UP-PF-E9': "The manager has no usable Sethlans share set. An admin sets it on the manager.",
    'UP-PF-E10': "Set and confirm the share folder in Tools > Sethlans > Settings…",
    'UP-PF-E11': "Pick a zip inside the share folder {folder}.",
    'UP-PF-E12': "Pick one project; a new name needs 4 to 40 characters.",
    'UP-PF-E13': "A send is already running.",
    'UP-PF-E15': "{job} uses Basic settings, which the farm cannot render. Switch the job to a Graph or a saved Preset.",
    'UP-PF-E16': "This project loads plugins from folders outside it, which the farm does not get: {folders}. "
                 "Move those plugins into the project's Plugins folder.",
    'UP-PF-E17': "The farm turns the Sethlans plugin off, so the project itself must turn on Movie Render Queue ({names}). "
                 "Enable it in Edit > Plugins (that writes it into the project file) and save.",
    'UP-PF-W1': "The farm renders {project} with {farm}; this editor is {editor}.",
    'UP-PF-W2': "This project has C++ code. The zip carries this computer's compiled files; "
                "workers on another OS cannot load them.",
    'UP-PF-W3': "Your share folder {mine} differs from the manager's {theirs}; make sure it is the same folder.",
    'UP-PF-W5': "This plugin is {mine}; the manager offers {theirs}. Download it from the manager's Plugins page.",
    'UP-PF-W6': "The plugin's editor module did not load or is from another build. "
                "Reinstall the plugin from the manager's Plugins page.",
    'UP-PF-N1': "This project uses these plugins; every worker needs them: {names}. Plugins installed in the engine "
                "and on by default (for example from Fab) are not listed; workers need those too.",
    'UP-PF-N4': "Job-level graph variable overrides are not sent.",
    'UP-PF-N5': "{job}: sent without sound (the preset has no audio output).",
}


def _jobs(facts, plan):
    """The ticked jobs, in queue order; an index that is not in the queue is a fault of the caller."""
    known = {job.index for job in facts.jobs}
    missing = [index for index in plan.ticked if index not in known]
    if missing:
        raise ValueError(f"ticked job index {missing[0]} is not in the editor's queue")
    return [job for job in facts.jobs if job.index in plan.ticked]


def _series_ok(version):
    try:
        build = parse_build(version)
    except ValueError:
        return False
    return f"{build.major}.{build.minor}" in _build.SUPPORTED_SERIES


def _job_findings(jobs):
    """E4, E5 and E15 in that order, each over every ticked job."""
    graph_or_preset = [job for job in jobs if job.config_mode != 'basic']
    found = [finding(ERROR, 'UP-PF-E4', TEXTS['UP-PF-E4'].format(job=job.name)) for job in graph_or_preset
             if not job.map_path or not job.sequence_path or not job.preset_path]
    for job in graph_or_preset:
        for path in (job.map_path, job.sequence_path, job.preset_path):
            if path and not _object_path_ok(path):
                found.append(finding(ERROR, 'UP-PF-E5', TEXTS['UP-PF-E5'].format(job=job.name, path=path)))
    return found, [job for job in jobs if job.config_mode == 'basic']


def _object_path_ok(path):
    try:
        validate_object_path(path)
    except ValueError:
        return False
    return True


def _uproject_reason(facts):
    """Why the project folder or file name breaks the farm's rule, or ``""``."""
    if facts.uproject_error:
        return facts.uproject_error
    stem = os.path.splitext(os.path.basename(facts.project_file))[0]
    folder = os.path.basename(os.path.normpath(facts.project_dir))
    try:
        validate_uproject_relpath(f"{folder}/{stem}.uproject")
    except ValueError as exc:
        return str(exc)
    return ""


def _share_root_ok(root):
    try:
        validate_unc_dir(root)
    except ValueError:
        return False
    return True


def _zip_ok(plan, share_folder):
    """UP-PF-E11's path part, lexical only (no file access): a ``.zip`` inside the share folder with a
    share-relative path the farm takes.  The child checks the real paths."""
    zip_path = plan.existing_zip
    if not zip_path or not os.path.isabs(zip_path) or not os.path.isabs(share_folder):
        return False
    zip_norm, root_norm = os.path.normpath(zip_path), os.path.normpath(share_folder)
    try:
        inside = os.path.commonpath([os.path.normcase(zip_norm), os.path.normcase(root_norm)])
    except ValueError:  # another drive
        return False
    if inside != os.path.normcase(root_norm) or os.path.normcase(zip_norm) == inside:
        return False
    try:
        validate_share_relpath(os.path.relpath(zip_norm, root_norm).replace(os.sep, '/'), kind="file", suffix=".zip")
    except ValueError:
        return False
    return True


def _project_choice_ok(plan):
    if plan.project_ticks != 1:
        return False
    if plan.project_mode == 'new':
        return NAME_MIN <= len(plan.project_name.strip()) <= NAME_MAX
    return bool(plan.project_id)


def _err(code, text=None, items=()):
    return finding(ERROR, code, TEXTS[code] if text is None else text, items)


def _start_errors(facts, plan, connection):
    """E1 to E3."""
    found = []
    if connection is None or not connection.has_token:
        found.append(_err('UP-PF-E1'))
    version = editor_build(facts.engine_version)
    if not _series_ok(version):
        series = ", ".join(_build.SUPPORTED_SERIES)
        found.append(_err('UP-PF-E2', TEXTS['UP-PF-E2'].format(series=series, version=version)))
    if not plan.ticked:
        found.append(_err('UP-PF-E3'))
    return found


def _project_errors(facts, plan):
    """E6 to E9."""
    found = []
    if plan.archive_mode == 'zip' and facts.dirty_packages:
        found.append(_err('UP-PF-E6', items=facts.dirty_packages))
    reason = _uproject_reason(facts)
    if reason:
        found.append(_err('UP-PF-E7', TEXTS['UP-PF-E7'].format(reason=reason)))
    if facts.uproject is not None and facts.uproject.lists_sethlans:
        found.append(_err('UP-PF-E8'))
    if not plan.manager_share_root or not _share_root_ok(plan.manager_share_root):
        found.append(_err('UP-PF-E9'))
    return found


def _share_errors(plan, settings):
    """E10 to E12."""
    found = []
    if not settings.share_folder:
        found.append(_err('UP-PF-E10'))
    elif plan.archive_mode == 'existing' and not _zip_ok(plan, settings.share_folder):
        found.append(_err('UP-PF-E11', TEXTS['UP-PF-E11'].format(folder=settings.share_folder)))
    if not _project_choice_ok(plan):
        found.append(_err('UP-PF-E12'))
    return found


def _errors(facts, plan, connection, settings, task_running, store_refusal):
    job_errors, basic = _job_findings(_jobs(facts, plan))
    found = _start_errors(facts, plan, connection) + job_errors + _project_errors(facts, plan)
    found += _share_errors(plan, settings)
    if task_running:
        found.append(_err('UP-PF-E13'))
    if store_refusal:
        found.append(_err('UP-PF-E14', store_refusal))
    found += [_err('UP-PF-E15', TEXTS['UP-PF-E15'].format(job=job.name)) for job in basic]
    return found + _outside_plugin_dirs(facts) + _missing_farm_plugins(facts)


def _outside_plugin_dirs(facts):
    """E16: ``AdditionalPluginDirectories`` entries outside the project folder (lexical, no file access)."""
    entries = facts.uproject.additional_plugin_dirs if facts.uproject is not None else ()
    outside = [entry for entry in entries if paths.resolve_inside(facts.project_dir, entry) is None]
    if not outside:
        return []
    shown = ", ".join(clean_text(entry, 100) for entry in outside[:5]) + (", ..." if len(outside) > 5 else "")
    return [_err('UP-PF-E16', TEXTS['UP-PF-E16'].format(folders=shown), outside)]


def _missing_farm_plugins(facts):
    """E17: farm plugins the ``.uproject`` does not list enabled (names case-insensitive; unreadable file: none)."""
    if facts.uproject is None:
        return []
    listed = {name.lower() for name in facts.uproject.enabled_plugins}
    missing = [name for name in FARM_PLUGINS if name.lower() not in listed]
    if not missing:
        return []
    return [_err('UP-PF-E17', TEXTS['UP-PF-E17'].format(names=", ".join(missing)), missing)]


def _code_items(facts):
    """The project (by its ``.uproject`` name) and the project plugins that have C++ ``Modules``."""
    items = []
    if facts.uproject is not None and facts.uproject.has_modules:
        items.append(os.path.splitext(os.path.basename(facts.project_file))[0])
    return items + [name for name, has_modules in facts.project_plugins if has_modules]


def _warnings(facts, plan, settings, system):
    found = []

    def add(code, **values):
        found.append(finding(WARNING, code, TEXTS[code].format(**values)))

    editor = editor_build(facts.engine_version)
    if plan.project_mode == 'existing' and plan.project_engine_build and plan.project_engine_build != editor:
        add('UP-PF-W1', project=plan.project_name, farm=plan.project_engine_build, editor=editor)
    code_items = _code_items(facts)
    if code_items:
        found.append(finding(WARNING, 'UP-PF-W2', TEXTS['UP-PF-W2'], code_items))
    if (system == 'win32' and settings.share_folder and _share_root_ok(settings.share_folder)
            and plan.manager_share_root and _share_root_ok(plan.manager_share_root)
            and not shares_match(settings.share_folder, plan.manager_share_root)):
        add('UP-PF-W3', mine=settings.share_folder, theirs=plan.manager_share_root)
    if plan.manager_addon_version and plan.manager_addon_version != plan.addon_version:
        add('UP-PF-W5', mine=clean_text(plan.addon_version, VERSION_CHARS),
            theirs=clean_text(plan.manager_addon_version, VERSION_CHARS))
    if facts.build_stamp is None or facts.build_stamp != _build.SOURCE_DIGEST:
        add('UP-PF-W6')
    return found


def _notes(facts, jobs):
    found = []
    enabled = facts.uproject.enabled_plugins if facts.uproject is not None else ()
    engine = {name.lower() for name in FARM_PLUGINS + VIA_MOVIE_RENDER_PIPELINE}
    names = sorted(name for name in set(enabled) | {name for name, _ in facts.project_plugins}
                   if not is_sethlans(name) and name.lower() not in engine)
    if names:
        found.append(finding(NOTE, 'UP-PF-N1', TEXTS['UP-PF-N1'].format(names=", ".join(names))))
    graphs = [job for job in jobs if job.config_mode == 'graph']
    if graphs:
        found.append(finding(NOTE, 'UP-PF-N4', TEXTS['UP-PF-N4']))
    found.extend(finding(NOTE, 'UP-PF-N5', TEXTS['UP-PF-N5'].format(job=job.name))
                 for job in graphs if not job.has_audio_output)
    return found


def evaluate(facts, plan, connection, settings, *, task_running=False, store_refusal="", system=sys.platform):
    """Every finding the editor can decide, errors in code order, then warnings, then notes (UP-PF-2..4).

    ``connection`` is the stored ``store.Connection`` or ``None``; ``store_refusal`` is the text of a refused
    per-user folder (E14), ``""`` when it is fine.
    """
    errors = _errors(facts, plan, connection, settings, task_running, store_refusal)
    return errors + _warnings(facts, plan, settings, system) + _notes(facts, _jobs(facts, plan))


def has_errors(findings):
    """``True`` when any finding blocks the send."""
    return any(f.level == ERROR for f in findings)
